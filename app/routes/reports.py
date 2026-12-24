from datetime import datetime, date
from flask import Blueprint, render_template, request
from flask_login import login_required
from app.models.entry import JournalEntry, JournalLine
from app.models.account import Account
from app import db
from sqlalchemy import func
from collections import defaultdict

reports_bp = Blueprint('reports', __name__)


def _parse_date(s):
    s = (s or '').strip()
    if not s:
        return None
    for fmt in ('%d/%m/%y', '%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _norm_code(c):
    d = str(c or '').replace(' ', '').replace('.', '').replace('-', '')
    if len(d) == 8 and not d.startswith('0'):
        d = '0' + d
    return d


@reports_bp.route('/')
@login_required
def index():
    return render_template('reports/index.html')


@reports_bp.route('/trial-balance')
@login_required
def trial_balance():
    """Balance des comptes (Résumé) — hiérarchie + filtre dates."""
    date_from = _parse_date(request.args.get('date_from'))
    date_to = _parse_date(request.args.get('date_to'))

    q = db.session.query(
        Account.id,
        Account.code,
        Account.name,
        Account.level,
        func.coalesce(func.sum(JournalLine.amount_mga).filter(JournalLine.side == 'debit'), 0).label('debit_mga'),
        func.coalesce(func.sum(JournalLine.amount_mga).filter(JournalLine.side == 'credit'), 0).label('credit_mga'),
        func.coalesce(func.sum(JournalLine.amount_usd).filter(JournalLine.side == 'debit'), 0).label('debit_usd'),
        func.coalesce(func.sum(JournalLine.amount_usd).filter(JournalLine.side == 'credit'), 0).label('credit_usd'),
        func.coalesce(func.sum(JournalLine.amount_eur).filter(JournalLine.side == 'debit'), 0).label('debit_eur'),
        func.coalesce(func.sum(JournalLine.amount_eur).filter(JournalLine.side == 'credit'), 0).label('credit_eur'),
    ).join(JournalLine, JournalLine.account_id == Account.id)\
     .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)

    if date_from:
        q = q.filter(JournalEntry.entry_date >= date_from)
    if date_to:
        q = q.filter(JournalEntry.entry_date <= date_to)

    results = q.group_by(Account.id).order_by(Account.code).all()

    # Noms des niveaux parents
    all_accounts = { _norm_code(a.code): a for a in Account.query.filter_by(is_active=True).all() }

    def name_for(prefix):
        a = all_accounts.get(prefix)
        if a:
            return a.name
        # fallback labels
        if len(prefix) == 2:
            return 'Section'
        if len(prefix) == 4:
            return 'Chapitre'
        if len(prefix) == 6:
            return 'Paragraphe'
        return ''

    # Agrégation par préfixe (section / chapitre / paragraphe)
    agg = defaultdict(lambda: {
        'debit_mga': 0, 'credit_mga': 0,
        'debit_usd': 0, 'credit_usd': 0,
        'debit_eur': 0, 'credit_eur': 0,
    })
    leaves = []
    for r in results:
        n = _norm_code(r.code)
        row = {
            'code': r.code,
            'norm': n,
            'name': r.name,
            'level': 4,
            'debit_mga': float(r.debit_mga or 0),
            'credit_mga': float(r.credit_mga or 0),
            'debit_usd': float(r.debit_usd or 0),
            'credit_usd': float(r.credit_usd or 0),
            'debit_eur': float(r.debit_eur or 0),
            'credit_eur': float(r.credit_eur or 0),
        }
        leaves.append(row)
        for plen in (2, 4, 6):
            if len(n) >= plen:
                p = n[:plen]
                for k in ('debit_mga', 'credit_mga', 'debit_usd', 'credit_usd', 'debit_eur', 'credit_eur'):
                    agg[p][k] += row[k]

    # Construire arbre ordonné
    rows = []
    seen = set()
    for leaf in sorted(leaves, key=lambda x: x['norm']):
        n = leaf['norm']
        for plen, lvl, cls in ((2, 1, 'sec'), (4, 2, 'chap'), (6, 3, 'par')):
            if len(n) >= plen:
                p = n[:plen]
                if p not in seen:
                    seen.add(p)
                    a = agg[p]
                    rows.append({
                        'code': p,
                        'norm': p,
                        'name': name_for(p),
                        'level': lvl,
                        'cls': cls,
                        **a,
                    })
        leaf['cls'] = 'leaf'
        rows.append(leaf)

    return render_template(
        'reports/trial_balance.html',
        rows=rows,
        date_from=date_from.strftime('%d/%m/%y') if date_from else '',
        date_to=date_to.strftime('%d/%m/%y') if date_to else '',
    )


@reports_bp.route('/etats-financiers')
@login_required
def etats_financiers():
    """États financiers simplifiés : soldes par section du plan comptable."""
    date_from = _parse_date(request.args.get('date_from'))
    date_to = _parse_date(request.args.get('date_to'))

    q = db.session.query(
        Account.code,
        Account.name,
        Account.level,
        func.coalesce(func.sum(JournalLine.amount_mga).filter(JournalLine.side == 'debit'), 0).label('debit'),
        func.coalesce(func.sum(JournalLine.amount_mga).filter(JournalLine.side == 'credit'), 0).label('credit'),
    ).outerjoin(JournalLine, JournalLine.account_id == Account.id)\
     .outerjoin(JournalEntry, JournalEntry.id == JournalLine.entry_id)

    if date_from:
        q = q.filter(db.or_(JournalEntry.entry_date == None, JournalEntry.entry_date >= date_from))
    if date_to:
        q = q.filter(db.or_(JournalEntry.entry_date == None, JournalEntry.entry_date <= date_to))

    results = q.group_by(Account.id).order_by(Account.code).all()

    sections = []
    for r in results:
        n = _norm_code(r.code)
        if len(n) < 2:
            continue
        debit = float(r.debit or 0)
        credit = float(r.credit or 0)
        solde = debit - credit
        if debit == 0 and credit == 0:
            continue
        sections.append({
            'code': r.code,
            'name': r.name,
            'level': r.level or 4,
            'debit': debit,
            'credit': credit,
            'solde': solde,
        })

    # Agrégation sections (2 premiers chiffres)
    by_section = defaultdict(lambda: {'debit': 0, 'credit': 0, 'name': '', 'code': ''})
    for s in sections:
        n = _norm_code(s['code'])
        key = n[:2] if len(n) >= 2 else n
        by_section[key]['debit'] += s['debit']
        by_section[key]['credit'] += s['credit']
        if not by_section[key]['name']:
            by_section[key]['name'] = s['name'] if len(n) <= 2 else f'Section {key}'
            by_section[key]['code'] = key

    section_rows = []
    for k in sorted(by_section.keys()):
        v = by_section[k]
        section_rows.append({
            'code': v['code'],
            'name': v['name'],
            'debit': v['debit'],
            'credit': v['credit'],
            'solde': v['debit'] - v['credit'],
        })

    return render_template(
        'reports/etats_financiers.html',
        rows=section_rows,
        detail=sections[:200],
        date_from=date_from.strftime('%d/%m/%y') if date_from else '',
        date_to=date_to.strftime('%d/%m/%y') if date_to else '',
    )


@reports_bp.route('/flux-tresorerie')
@login_required
def flux_tresorerie():
    """Flux de trésorerie : mouvements sur comptes de trésorerie (codes 5x typiques)."""
    date_from = _parse_date(request.args.get('date_from'))
    date_to = _parse_date(request.args.get('date_to'))

    # Comptes dont le code normalisé commence par 5 (trésorerie classique) ou nom contenant caisse/banque
    accounts = Account.query.filter_by(is_active=True).all()
    cash_ids = []
    for a in accounts:
        n = _norm_code(a.code)
        name_l = (a.name or '').lower()
        if n.startswith('5') or 'caisse' in name_l or 'banque' in name_l or 'trésor' in name_l:
            cash_ids.append(a.id)

    lines = []
    if cash_ids:
        q = db.session.query(JournalLine, JournalEntry, Account)\
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)\
            .join(Account, Account.id == JournalLine.account_id)\
            .filter(JournalLine.account_id.in_(cash_ids))\
            .filter(JournalEntry.status != 'cancelled')
        if date_from:
            q = q.filter(JournalEntry.entry_date >= date_from)
        if date_to:
            q = q.filter(JournalEntry.entry_date <= date_to)
        q = q.order_by(JournalEntry.entry_date.desc(), JournalEntry.id.desc()).limit(300)
        for line, entry, acc in q.all():
            amt = float(line.amount_mga or 0)
            lines.append({
                'date': entry.entry_date.strftime('%d/%m/%y') if entry.entry_date else '',
                'ref': entry.entry_number or entry.id,
                'account': f'{acc.code} {acc.name}',
                'label': entry.description or '',
                'debit': amt if line.side == 'debit' else 0,
                'credit': amt if line.side == 'credit' else 0,
            })

    total_d = sum(x['debit'] for x in lines)
    total_c = sum(x['credit'] for x in lines)
    return render_template(
        'reports/flux_tresorerie.html',
        lines=lines,
        total_d=total_d,
        total_c=total_c,
        date_from=date_from.strftime('%d/%m/%y') if date_from else '',
        date_to=date_to.strftime('%d/%m/%y') if date_to else '',
        cash_count=len(cash_ids),
    )


@reports_bp.route('/comptes-rendus')
@login_required
def comptes_rendus():
    """Comptes rendus d'activité : synthèse des activités cartes."""
    from app.models.project import CardActivity, Card, Board, BoardList
    acts = (
        CardActivity.query
        .order_by(CardActivity.created_at.desc())
        .limit(150)
        .all()
    )
    rows = []
    for a in acts:
        card = Card.query.get(a.card_id)
        board_name = ''
        list_name = ''
        title = ''
        if card:
            title = card.title
            if card.list_id:
                lst = BoardList.query.get(card.list_id)
                if lst:
                    list_name = lst.name
                    if lst.board_id:
                        b = Board.query.get(lst.board_id)
                        board_name = b.name if b else ''
        rows.append({
            'date': a.created_at.strftime('%d/%m/%y %H:%M') if a.created_at else '',
            'user': a.user.display_name() if a.user else '—',
            'action': a.action,
            'card': title,
            'board': board_name,
            'list': list_name,
        })
    return render_template('reports/comptes_rendus.html', rows=rows)
