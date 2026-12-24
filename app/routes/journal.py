import os
import uuid
from datetime import datetime, date
from decimal import Decimal
from flask import jsonify, Blueprint, render_template, redirect, url_for, flash, request, current_app, send_from_directory, abort
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from app import db
from app.models.entry import JournalEntry, JournalLine, Attachment
from app.models.account import Account
from app.models.operator import Operator
from app.models.period import Period
from app.models.cost_center import CostCenter

journal_bp = Blueprint('journal', __name__)


def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in current_app.config['ALLOWED_EXTENSIONS']


def _operator_code_for_user(user):
    """Code court pour la clé : opérateur lié, sinon 3 premières lettres du login."""
    if user.operator and user.operator.code:
        return user.operator.code.strip()[:6]
    uname = (user.username or 'USR').strip()
    # Garder casse type Chr / Lyd (1re majuscule si possible)
    code = uname[:3]
    if code:
        code = code[0].upper() + code[1:]
    return code or 'USR'


def generate_entry_code(user, entry_date=None):
    """Génère Ecr{Op}{ddmmyy}{001} — ex. EcrAdm041026001."""
    op_code = _operator_code_for_user(user)
    d = entry_date or date.today()
    date_part = d.strftime('%d%m%y')  # 041026
    prefix = f"Ecr{op_code}{date_part}"
    # Incrément pour ce préfixe (nouvelles + anciennes variantes)
    last = JournalEntry.query.filter(
        JournalEntry.entry_code.like(f"{prefix}%")
    ).order_by(JournalEntry.id.desc()).first()
    next_num = 1
    if last and last.entry_code and last.entry_code.startswith(prefix):
        try:
            next_num = int(last.entry_code[len(prefix):]) + 1
        except ValueError:
            next_num = 1
    else:
        # aussi compter les anciennes clés ECR-Op-...
        count = JournalEntry.query.filter(
            JournalEntry.entry_code.like(f"ECR-{op_code}-%")
        ).count()
        if count:
            next_num = count + 1
    return f"{prefix}{next_num:03d}"


@journal_bp.route('/')
@login_required
def list_entries():
    page = request.args.get('page', 1, type=int)
    entries = (
        JournalEntry.query
        .filter(JournalEntry.status != 'cancelled')
        .order_by(JournalEntry.entry_date.desc(), JournalEntry.id.desc())
        .paginate(page=page, per_page=20)
    )
    return render_template('journal/list.html', entries=entries)


@journal_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new_entry():
    if not current_user.can_edit_journal():
        abort(403)
    
    accounts = Account.query.filter_by(is_active=True, level=4).order_by(Account.code).all()
    # Filtrer selon les droits comptes de l'utilisateur
    allowed = current_user.allowed_account_ids()
    if allowed is not None:
        accounts = [a for a in accounts if a.id in allowed]
    operators = Operator.query.filter_by(is_active=True).all()
    today = date.today()
    today_display = today.strftime('%d/%m/%y')
    default_description = (request.args.get('desc') or '').strip()
    from_card = request.args.get('from_card') or ''
    
    if request.method == 'POST':
        entry_date_str = request.form.get('entry_date', '').strip()
        description = request.form.get('description', '').strip()
        credit_account_id = request.form.get('credit_account_id') or None
        debit_account_id = request.form.get('debit_account_id') or None
        # Saisie code compte en texte
        credit_code = (request.form.get('credit_account_code') or '').replace(' ', '').replace('.', '').replace('-', '')
        debit_code = (request.form.get('debit_account_code') or '').replace(' ', '').replace('.', '').replace('-', '')
        if credit_code and not credit_account_id:
            acc = Account.query.filter_by(code=credit_code).first()
            if not acc:
                # essayer sans zéro initial
                acc = Account.query.filter(Account.code.like(f'%{credit_code}')).first()
            if acc:
                credit_account_id = str(acc.id)
        if debit_code and not debit_account_id:
            acc = Account.query.filter_by(code=debit_code).first()
            if not acc:
                acc = Account.query.filter(Account.code.like(f'%{debit_code}')).first()
            if acc:
                debit_account_id = str(acc.id)
        amount_str = (request.form.get('amount', '') or '0').replace(' ', '').replace(',', '.')
        amount_debit_str = amount_str  # même montant que le crédit
        currency = request.form.get('currency', 'MGA')
        currency_debit = currency
        
        # Accepte jj/mm/aa ou jj/mm/aaaa ou yyyy-mm-dd
        entry_date = None
        for fmt in ('%d/%m/%y', '%d/%m/%Y', '%Y-%m-%d'):
            try:
                entry_date = datetime.strptime(entry_date_str, fmt).date()
                break
            except (ValueError, TypeError):
                continue
        if entry_date is None:
            flash('Date invalide. Utilisez le format jj/mm/aa (ex. 20/09/26).', 'danger')
            return render_template('journal/form.html', default_description=default_description, from_card=from_card, accounts=accounts, operators=operators, today_display=today_display)
        
        if not description or not credit_account_id or not debit_account_id:
            flash('Date, description, compte de crédit et compte de débit sont obligatoires.', 'danger')
            return render_template('journal/form.html', default_description=default_description, from_card=from_card, accounts=accounts, operators=operators, today_display=today_display)
        
        if str(credit_account_id) == str(debit_account_id):
            flash('Le compte de débit ne peut pas être identique au compte de crédit.', 'danger')
            return render_template('journal/form.html', default_description=default_description, from_card=from_card, accounts=accounts, operators=operators, today_display=today_display)
        
        try:
            amount = Decimal(str(amount_str).replace(',', '.'))
            amount_debit = Decimal(str(amount_debit_str).replace(',', '.'))
        except Exception:
            flash('Montant invalide.', 'danger')
            return render_template('journal/form.html', default_description=default_description, from_card=from_card, accounts=accounts, operators=operators, today_display=today_display)
        
        # Opérateur lié à l'utilisateur ou premier disponible
        operator = current_user.operator
        if not operator:
            operator = Operator.query.filter_by(is_active=True).first()
        period = Period.query.filter_by(is_current=True).first()
        
        entry_code = generate_entry_code(current_user, entry_date)
        entry = JournalEntry(
            entry_code=entry_code,
            entry_date=entry_date,
            description=description,
            operator_id=operator.id if operator else None,
            created_by_id=current_user.id,
            period_id=period.id if period else None,
            status='posted'
        )
        db.session.add(entry)
        db.session.flush()
        
        # Ligne crédit
        credit_mga = credit_usd = credit_eur = Decimal('0')
        if currency == 'MGA':
            credit_mga = amount
        elif currency == 'USD':
            credit_usd = amount
        else:
            credit_eur = amount
        
        line_credit = JournalLine(
            entry_id=entry.id,
            account_id=int(credit_account_id),
            side='credit',
            amount_mga=credit_mga,
            amount_usd=credit_usd,
            amount_eur=credit_eur
        )
        db.session.add(line_credit)
        
        # Ligne débit
        debit_mga = debit_usd = debit_eur = Decimal('0')
        if currency_debit == 'MGA':
            debit_mga = amount_debit
        elif currency_debit == 'USD':
            debit_usd = amount_debit
        else:
            debit_eur = amount_debit
        
        line_debit = JournalLine(
            entry_id=entry.id,
            account_id=int(debit_account_id),
            side='debit',
            amount_mga=debit_mga,
            amount_usd=debit_usd,
            amount_eur=debit_eur
        )
        db.session.add(line_debit)
        
        db.session.flush()
        entry.recalculate_totals()
        
        if not entry.is_balanced:
            flash('Attention : l\'écriture n\'est pas équilibrée. Elle a été enregistrée en brouillon.', 'warning')
        entry.status = 'draft'  # confirmation Validé/Annulé sur la page détail
        
        # Pièces jointes
        files = request.files.getlist('attachments')
        for f in files:
            if f and f.filename and allowed_file(f.filename):
                original = secure_filename(f.filename)
                ext = original.rsplit('.', 1)[1].lower()
                safe_code = entry.entry_code.replace("/", "-").replace(" ", "")
                stored = f"{safe_code}_{uuid.uuid4().hex[:8]}.{ext}"
                filepath = os.path.join(current_app.config['UPLOAD_FOLDER'], stored)
                f.save(filepath)
                att = Attachment(
                    entry_id=entry.id,
                    original_filename=original,
                    stored_filename=stored,
                    file_type=f.content_type,
                    file_size=os.path.getsize(filepath),
                    uploaded_by_id=current_user.id
                )
                db.session.add(att)
        
        db.session.commit()
        return redirect(url_for('journal.view_entry', entry_id=entry.id, confirm=1))
    
    return render_template('journal/form.html', default_description=default_description, from_card=from_card, accounts=accounts, operators=operators, today_display=today_display)


@journal_bp.route('/<int:entry_id>')
@login_required
def view_entry(entry_id):
    entry = JournalEntry.query.get_or_404(entry_id)
    return render_template('journal/view.html', entry=entry)


@journal_bp.route('/attachment/<int:att_id>')
@login_required
def download_attachment(att_id):
    att = Attachment.query.get_or_404(att_id)
    return send_from_directory(
        current_app.config['UPLOAD_FOLDER'],
        att.stored_filename,
        as_attachment=True,
        download_name=att.original_filename
    )


@journal_bp.route('/<int:entry_id>/validate', methods=['POST'])
@login_required
def validate_entry(entry_id):
    if not current_user.can_edit_journal():
        abort(403)
    entry = JournalEntry.query.get_or_404(entry_id)
    entry.status = 'posted'
    db.session.commit()
    flash(f'Écriture {entry.entry_code} validée.', 'success')
    return redirect(url_for('journal.list_entries'))


@journal_bp.route('/<int:entry_id>/cancel', methods=['POST'])
@login_required
def cancel_entry(entry_id):
    if not current_user.can_edit_journal():
        abort(403)
    entry = JournalEntry.query.get_or_404(entry_id)
    entry.status = 'cancelled'
    db.session.commit()
    flash(f'Écriture {entry.entry_code} annulée.', 'warning')
    return redirect(url_for('journal.list_entries'))


@journal_bp.route('/<int:entry_id>/delete', methods=['POST'])
@login_required
def delete_entry(entry_id):
    """Suppression définitive d'une écriture (lignes + PJ en base)."""
    if not current_user.can_edit_journal():
        abort(403)
    entry = JournalEntry.query.get_or_404(entry_id)
    code = entry.entry_code
    # PJ fichiers disque (best-effort)
    upload_dir = current_app.config.get('UPLOAD_FOLDER')
    for att in list(entry.attachments or []):
        if upload_dir and att.stored_filename:
            try:
                import os
                path = os.path.join(upload_dir, att.stored_filename)
                if os.path.isfile(path):
                    os.remove(path)
            except Exception:
                pass
        db.session.delete(att)
    for line in list(entry.lines or []):
        db.session.delete(line)
    db.session.delete(entry)
    db.session.commit()
    flash(f'Écriture {code} supprimée définitivement.', 'success')
    return redirect(url_for('journal.list_entries'))


@journal_bp.route('/api/offline-sync', methods=['POST'])
@login_required
def offline_sync_entry():
    """Réception d'une écriture saisie hors ligne (JSON + PJ en base64)."""
    if not current_user.can_edit_journal():
        return jsonify({'error': 'forbidden'}), 403
    data = request.get_json(silent=True) or {}
    entry_date_str = (data.get('entry_date') or '').strip()
    description = (data.get('description') or '').strip()
    credit_account_id = data.get('credit_account_id') or None
    debit_account_id = data.get('debit_account_id') or None
    credit_code = (data.get('credit_account_code') or '').replace(' ', '').replace('.', '').replace('-', '')
    debit_code = (data.get('debit_account_code') or '').replace(' ', '').replace('.', '').replace('-', '')
    if credit_code and not credit_account_id:
        acc = Account.query.filter_by(code=credit_code).first()
        if not acc:
            acc = Account.query.filter(Account.code.like(f'%{credit_code}')).first()
        if acc:
            credit_account_id = str(acc.id)
    if debit_code and not debit_account_id:
        acc = Account.query.filter_by(code=debit_code).first()
        if not acc:
            acc = Account.query.filter(Account.code.like(f'%{debit_code}')).first()
        if acc:
            debit_account_id = str(acc.id)
    amount_str = (str(data.get('amount') or '0')).replace(' ', '').replace(',', '.')
    currency = data.get('currency') or 'MGA'
    entry_date = None
    for fmt in ('%d/%m/%y', '%d/%m/%Y', '%Y-%m-%d'):
        try:
            entry_date = datetime.strptime(entry_date_str, fmt).date()
            break
        except (ValueError, TypeError):
            continue
    if entry_date is None:
        return jsonify({'error': 'date_invalide'}), 400
    if not description:
        return jsonify({'error': 'description_requise'}), 400
    try:
        amount = Decimal(amount_str)
    except Exception:
        return jsonify({'error': 'montant_invalide'}), 400
    if not credit_account_id or not debit_account_id:
        return jsonify({'error': 'comptes_requis'}), 400
    if str(credit_account_id) == str(debit_account_id):
        return jsonify({'error': 'comptes_identiques'}), 400

    operator = current_user.operator
    if not operator:
        operator = Operator.query.filter_by(is_active=True).first()
    period = Period.query.filter_by(is_current=True).first()
    entry_code = generate_entry_code(current_user, entry_date)
    entry = JournalEntry(
        entry_code=entry_code,
        entry_date=entry_date,
        description=description,
        operator_id=operator.id if operator else None,
        created_by_id=current_user.id,
        period_id=period.id if period else None,
        status='draft'
    )
    db.session.add(entry)
    db.session.flush()

    credit_mga = credit_usd = credit_eur = Decimal('0')
    if currency == 'MGA':
        credit_mga = amount
    elif currency == 'USD':
        credit_usd = amount
    else:
        credit_eur = amount
    db.session.add(JournalLine(
        entry_id=entry.id, account_id=int(credit_account_id), side='credit',
        amount_mga=credit_mga, amount_usd=credit_usd, amount_eur=credit_eur
    ))
    db.session.add(JournalLine(
        entry_id=entry.id, account_id=int(debit_account_id), side='debit',
        amount_mga=credit_mga, amount_usd=credit_usd, amount_eur=credit_eur
    ))
    db.session.flush()
    entry.recalculate_totals()

    # PJ base64
    import base64
    for att in (data.get('attachments') or []):
        try:
            raw = att.get('data') or ''
            if ',' in raw:
                raw = raw.split(',', 1)[1]
            blob = base64.b64decode(raw)
            original = secure_filename(att.get('name') or 'piece.bin')
            ext = original.rsplit('.', 1)[-1].lower() if '.' in original else 'bin'
            if not allowed_file(original):
                continue
            safe_code = entry.entry_code.replace('/', '-').replace(' ', '')
            stored = f"{safe_code}_{uuid.uuid4().hex[:8]}.{ext}"
            filepath = os.path.join(current_app.config['UPLOAD_FOLDER'], stored)
            with open(filepath, 'wb') as fh:
                fh.write(blob)
            db.session.add(Attachment(
                entry_id=entry.id,
                original_filename=original,
                stored_filename=stored,
                file_type=att.get('type') or 'application/octet-stream',
                file_size=len(blob),
                uploaded_by_id=current_user.id
            ))
        except Exception as ex:
            current_app.logger.warning('offline att fail: %s', ex)

    db.session.commit()
    return jsonify({'ok': True, 'entry_id': entry.id, 'entry_code': entry.entry_code})


@journal_bp.route('/api/accounts-cache')
@login_required
def accounts_cache():
    """Liste légère des comptes pour cache hors ligne."""
    if not current_user.can_edit_journal() and not current_user.has_module('journal'):
        return jsonify([])
    accounts = Account.query.filter_by(is_active=True, level=4).order_by(Account.code).all()
    allowed = current_user.allowed_account_ids()
    if allowed is not None:
        accounts = [a for a in accounts if a.id in allowed]
    return jsonify([{'id': a.id, 'code': a.code, 'name': a.name} for a in accounts])
