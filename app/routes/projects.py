"""Module Projets – API type Trello."""
import os
import uuid
from datetime import datetime, date, timedelta
from flask import (
    Blueprint, render_template, redirect, url_for, flash, request,
    abort, jsonify, current_app
)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from app import db
from app.models.project import (
    Site, Board, BoardList, Card, CardMember, CardLabel,
    CardChecklist, CardChecklistItem, CardComment, CardAttachment,
    BoardMember, BoardAccount, BoardGroup, CardBudgetLine, CardDeleteRequest, CardActivity, BoardComment, DEFAULT_LISTS,
    Notification, notify_users,
)
from app.models.account import Account
from app.models.user import User

projects_bp = Blueprint('projects', __name__)

@projects_bp.before_request
@login_required
def _projects_access():
    if not current_user.is_admin() and not current_user.has_module('projects'):
        flash("Vous n'avez pas accès au module Projets.", 'warning')
        return redirect(current_user.first_allowed_url())


LABEL_COLORS = list(CardLabel.COLORS.keys())


def _parse_date(s):
    """Accepte jj/mm/aa, jj/mm/aa hh:mm, ou ISO. Retourne (date, time_str|None)."""
    s = (s or '').strip()
    if not s:
        return None, None
    time_str = None
    date_part = s
    if ' ' in s:
        date_part, t = s.split(' ', 1)
        t = t.replace(':', '')
        if len(t) >= 4:
            time_str = t[:2] + ':' + t[2:4]
        elif len(t) == 2:
            time_str = t + ':00'
    for fmt in ('%d/%m/%y', '%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(date_part, fmt).date(), time_str
        except ValueError:
            continue
    return None, None


def _fmt_dt(d, t):
    if not d:
        return ''
    base = d.strftime('%d/%m/%y')
    return f'{base} {t}' if t else base


# ─── Sites ───────────────────────────────────────────────
@projects_bp.route('/sites', methods=['GET', 'POST'])
@login_required
def manage_sites():
    if request.method == 'POST':
        name = (request.form.get('name') or '').strip()
        code = (request.form.get('code') or '').strip() or None
        if name:
            db.session.add(Site(name=name, code=code))
            db.session.commit()
            flash('Site créé.', 'success')
        return redirect(url_for('projects.manage_sites'))
    sites = Site.query.order_by(Site.name).all()
    return render_template('projects/sites.html', sites=sites)


# ─── Boards (liste des tableaux) ─────────────────────────
@projects_bp.route('/')
@login_required
def list_boards():
    # Assurer que les créateurs sont membres (tableaux existants)
    for b in Board.query.filter_by(is_archived=False).all():
        if b.created_by_id and not BoardMember.query.filter_by(board_id=b.id, user_id=b.created_by_id).first():
            db.session.add(BoardMember(board_id=b.id, user_id=b.created_by_id))
    db.session.commit()
    if current_user.is_admin():
        boards = Board.query.filter_by(is_archived=False).order_by(Board.created_at.desc()).all()
    else:
        member_ids = {m.board_id for m in BoardMember.query.filter_by(user_id=current_user.id).all()}
        # Cartes où l'utilisateur est membre
        from app.models.project import CardMember, CardChecklistItem, CardChecklist
        for cm in CardMember.query.filter_by(user_id=current_user.id).all():
            card = Card.query.get(cm.card_id)
            if card and card.list:
                member_ids.add(card.list.board_id)
        # Checklists où son nom apparaît
        name = (current_user.full_name or '').strip()
        if name:
            for it in CardChecklistItem.query.filter(CardChecklistItem.participants.ilike(f'%{name}%')).all():
                cl = CardChecklist.query.get(it.checklist_id)
                if cl:
                    card = Card.query.get(cl.card_id)
                    if card and card.list:
                        member_ids.add(card.list.board_id)
        boards = Board.query.filter(
            Board.is_archived == False,
            Board.id.in_(member_ids) if member_ids else Board.id == -1
        ).order_by(Board.created_at.desc()).all()
    groups = BoardGroup.query.order_by(BoardGroup.name).all()
    ungrouped = sorted([b for b in boards if not b.group_id], key=lambda b: (b.name or '').lower())
    boards = sorted(boards, key=lambda b: (b.name or '').lower())
    return render_template('projects/list.html', boards=boards, groups=groups, ungrouped=ungrouped, accounts=Account.query.filter_by(is_active=True).order_by(Account.code).all())


@projects_bp.route('/groups/new', methods=['POST'])
@login_required
def new_group():
    name = (request.form.get('name') or '').strip()
    if name:
        pos = BoardGroup.query.count()
        db.session.add(BoardGroup(name=name, position=pos))
        db.session.commit()
    return redirect(url_for('projects.list_boards'))


@projects_bp.route('/groups/<int:group_id>/rename', methods=['POST'])
@login_required
def rename_group(group_id):
    g = BoardGroup.query.get_or_404(group_id)
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'ok': False, 'error': 'Nom obligatoire'}), 400
    g.name = name
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/groups/<int:group_id>/delete', methods=['POST'])
@login_required
def delete_group(group_id):
    g = BoardGroup.query.get_or_404(group_id)
    for b in Board.query.filter_by(group_id=g.id).all():
        b.group_id = None
    db.session.delete(g)
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/<int:board_id>/group', methods=['POST'])
@login_required
def assign_board_group(board_id):
    board = Board.query.get_or_404(board_id)
    data = request.get_json(silent=True) or {}
    group_id = data.get('group_id')
    board.group_id = int(group_id) if group_id else None
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/reorder', methods=['POST'])
@login_required
def reorder_boards():
    data = request.get_json(silent=True) or {}
    for item in data.get('order', []):
        board = Board.query.get(item.get('id'))
        if board:
            board.position = item.get('position', 0)
            gid = item.get('group_id')
            board.group_id = int(gid) if gid else None
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/new', methods=['POST'])
@login_required
def new_board():
    name = (request.form.get('name') or '').strip()
    if not name:
        flash('Le nom du tableau est obligatoire.', 'danger')
        return redirect(url_for('projects.list_boards'))
    site_id = request.form.get('site_id') or None
    board = Board(
        name=name,
        description=request.form.get('description') or None,
        site_id=int(site_id) if site_id else None,
        background='dark',
        created_by_id=current_user.id,
    )
    db.session.add(board)
    db.session.flush()
    # Créateur = membre
    db.session.add(BoardMember(board_id=board.id, user_id=current_user.id))
    for i, ln in enumerate(DEFAULT_LISTS):
        db.session.add(BoardList(board_id=board.id, name=ln, position=i))
    db.session.commit()
    return redirect(url_for('projects.view_board', board_id=board.id))


# ─── Board Kanban ────────────────────────────────────────
@projects_bp.route('/<int:board_id>/rename', methods=['POST'])
@login_required
def rename_board(board_id):
    board = Board.query.get_or_404(board_id)
    name = ''
    if request.is_json and request.json:
        name = (request.json.get('name') or '').strip()
    if not name:
        name = (request.form.get('name') or '').strip()
    if name:
        board.name = name
        db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({'ok': True, 'name': board.name})
    return redirect(url_for('projects.view_board', board_id=board.id))


@projects_bp.route('/<int:board_id>/members', methods=['POST'])
@login_required
def toggle_board_member(board_id):
    board = Board.query.get_or_404(board_id)
    if not current_user.is_admin() and board.created_by_id != current_user.id:
        abort(403)
    user_id = request.form.get('user_id', type=int) or (request.json.get('user_id') if request.is_json else None)
    if not user_id:
        return jsonify({'ok': False}), 400
    existing = BoardMember.query.filter_by(board_id=board.id, user_id=user_id).first()
    if existing:
        db.session.delete(existing)
        action = 'removed'
    else:
        db.session.add(BoardMember(board_id=board.id, user_id=user_id))
        action = 'added'
    db.session.commit()
    return jsonify({'ok': True, 'action': action})


@projects_bp.route('/<int:board_id>/accounts', methods=['POST'])
@login_required
def toggle_board_account(board_id):
    board = Board.query.get_or_404(board_id)
    if not current_user.is_admin() and board.created_by_id != current_user.id:
        abort(403)
    data = request.get_json(silent=True) or {}
    account_id = data.get('account_id')
    add = data.get('add', True)
    if not account_id:
        return jsonify({'ok': False}), 400
    existing = BoardAccount.query.filter_by(board_id=board.id, account_id=account_id).first()
    if add and not existing:
        db.session.add(BoardAccount(board_id=board.id, account_id=account_id))
    elif not add and existing:
        db.session.delete(existing)
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/<int:board_id>/members/role', methods=['POST'])
@login_required
def set_member_role(board_id):
    board = Board.query.get_or_404(board_id)
    if not current_user.is_admin() and board.created_by_id != current_user.id:
        abort(403)
    data = request.get_json(silent=True) or {}
    user_id = data.get('user_id')
    role = data.get('role', 'member')
    bm = BoardMember.query.filter_by(board_id=board.id, user_id=user_id).first()
    if bm:
        bm.role = role
        db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/<int:board_id>')
@login_required
def view_board(board_id):
    board = Board.query.get_or_404(board_id)
    # Accès : admin, membre du tableau, membre d'une carte, ou assigné à une checklist
    if not current_user.is_admin():
        is_member = BoardMember.query.filter_by(board_id=board.id, user_id=current_user.id).first()
        if not is_member:
            from app.models.project import CardMember, CardChecklistItem, CardChecklist
            card_ids = [c.id for lst in board.lists for c in lst.cards]
            if card_ids:
                is_member = CardMember.query.filter(CardMember.card_id.in_(card_ids), CardMember.user_id == current_user.id).first()
            if not is_member:
                name = (current_user.full_name or '').strip()
                if name and card_ids:
                    is_member = CardChecklistItem.query.join(CardChecklist).filter(
                        CardChecklist.card_id.in_(card_ids),
                        CardChecklistItem.participants.ilike(f'%{name}%')
                    ).first()
        if not is_member:
            abort(403)
    # S'assurer que la liste Annulé existe
    existing = {l.name for l in board.lists.all()}
    if 'Annulé' not in existing:
        pos = board.lists.count()
        db.session.add(BoardList(board_id=board.id, name='Annulé', position=pos))
        db.session.commit()
    lists = board.lists.filter_by(is_archived=False).order_by(BoardList.position).all()
    # Membres du tableau pour les cartes
    board_members = BoardMember.query.filter_by(board_id=board.id).all()
    member_users = [m.user for m in board_members if m.user]
    all_users = User.query.filter_by(is_active=True).order_by(User.full_name).all()
    can_manage = _can_manage_board(board, current_user)
    # Comptes autorisés pour le budget de carte
    if current_user.is_admin():
        user_accounts = Account.query.filter_by(is_active=True).order_by(Account.code).limit(200).all()
    else:
        ids = current_user.allowed_account_ids()
        if ids is None:
            user_accounts = Account.query.filter_by(is_active=True).order_by(Account.code).limit(200).all()
        else:
            user_accounts = Account.query.filter(Account.id.in_(ids), Account.is_active.is_(True)).order_by(Account.code).all()
    pending_deletes = []
    if can_manage:
        pending_deletes = (
            CardDeleteRequest.query
            .filter_by(status='pending')
            .join(Card, CardDeleteRequest.card_id == Card.id)
            .join(BoardList, Card.list_id == BoardList.id)
            .filter(BoardList.board_id == board.id)
            .all()
        )
    return render_template(
        'projects/board.html',
        board=board,
        lists=lists,
        users=member_users or all_users,
        all_users=all_users,
        board_members=board_members,
        can_manage=can_manage,
        pending_deletes=pending_deletes,
        unread_card_ids=[n.card_id for n in Notification.query.filter_by(user_id=current_user.id, is_read=False).all() if n.card_id],
        user_accounts=user_accounts,
        board_account_ids=[ba.account_id for ba in BoardAccount.query.filter_by(board_id=board.id).all()],
        label_colors=LABEL_COLORS,
        label_hex=CardLabel.COLORS,
    )


# ─── Lists ───────────────────────────────────────────────
@projects_bp.route('/<int:board_id>/comments', methods=['GET', 'POST'])
@login_required
def board_comments(board_id):
    if request.method == 'POST':
        body = (request.json.get('body') if request.is_json else request.form.get('body') or '').strip()
        if body:
            db.session.add(BoardComment(board_id=board_id, user_id=current_user.id, body=body))
            db.session.commit()
        return jsonify({'ok': True})
    comments = BoardComment.query.filter_by(board_id=board_id).order_by(BoardComment.created_at).all()
    return jsonify({'ok': True, 'comments': [{
        'id': c.id, 'body': c.body, 'user': c.user.display_name() if c.user else '—',
        'user_id': c.user_id,
        'time': c.created_at.strftime('%H:%M') if c.created_at else '',
        'day': c.created_at.strftime('%d/%m/%y') if c.created_at else '',
        'can_edit': bool(c.user_id == current_user.id and c.created_at and (datetime.utcnow() - c.created_at).total_seconds() <= 600),
        'can_delete': bool(c.user_id == current_user.id or current_user.is_admin()),
    } for c in comments]})



@projects_bp.route('/board-comments/<int:comment_id>', methods=['POST', 'PUT', 'DELETE'])
@login_required
def edit_or_delete_board_comment(comment_id):
    c = BoardComment.query.get_or_404(comment_id)
    if c.user_id != current_user.id and not current_user.is_admin():
        return jsonify({'ok': False, 'error': 'Non autorisé'}), 403
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').lower()
    if request.method == 'DELETE' or action == 'delete':
        db.session.delete(c)
        db.session.commit()
        return jsonify({'ok': True})
    if action == 'edit' or request.method in ('POST', 'PUT'):
        if c.created_at:
            age = (datetime.utcnow() - c.created_at).total_seconds()
            if age > 600 and not current_user.is_admin():
                return jsonify({'ok': False, 'error': 'Délai de modification dépassé (10 min).'}), 400
        body = (data.get('body') or '').strip()
        if not body:
            return jsonify({'ok': False, 'error': 'Message vide'}), 400
        c.body = body
        db.session.commit()
        return jsonify({'ok': True})
    return jsonify({'ok': False}), 400


@projects_bp.route('/<int:board_id>/lists', methods=['POST'])
@login_required
def add_list(board_id):
    board = Board.query.get_or_404(board_id)
    name = (request.form.get('name') or '').strip() or 'Nouvelle liste'
    pos = board.lists.count()
    lst = BoardList(board_id=board.id, name=name, position=pos)
    db.session.add(lst)
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'ok': True, 'id': lst.id, 'name': lst.name})
    return redirect(url_for('projects.view_board', board_id=board.id))


@projects_bp.route('/lists/<int:list_id>/rename', methods=['POST'])
@login_required
def rename_list(list_id):
    lst = BoardList.query.get_or_404(list_id)
    name = (request.form.get('name') or '').strip()
    if name:
        lst.name = name
        db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'ok': True})
    return redirect(url_for('projects.view_board', board_id=lst.board_id))


@projects_bp.route('/lists/<int:list_id>/archive', methods=['POST'])
@login_required
def archive_list(list_id):
    lst = BoardList.query.get_or_404(list_id)
    bid = lst.board_id
    lst.is_archived = True
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'ok': True})
    return redirect(url_for('projects.view_board', board_id=bid))


# ─── Cards ───────────────────────────────────────────────

def _can_manage_board(board, user):
    """Admin, créateur du tableau, ou membre role=manager."""
    if not board or not user:
        return False
    if getattr(user, 'is_admin', lambda: False)():
        return True
    if board.created_by_id == user.id:
        return True
    m = BoardMember.query.filter_by(board_id=board.id, user_id=user.id).first()
    return bool(m and (m.role or '') == 'manager')



def _card_plan_accounts(card):
    """Comptes autorisés du tableau, sinon comptes accessibles à l'utilisateur."""
    board = card.list.board if card.list else None
    accounts = []
    if board:
        ba_ids = [ba.account_id for ba in BoardAccount.query.filter_by(board_id=board.id).all()]
        if ba_ids:
            accounts = Account.query.filter(Account.id.in_(ba_ids), Account.is_active.is_(True)).order_by(Account.code).all()
    if not accounts:
        allowed = current_user.allowed_account_ids() if hasattr(current_user, 'allowed_account_ids') else None
        q = Account.query.filter_by(is_active=True)
        if allowed is not None:
            q = q.filter(Account.id.in_(list(allowed) or [-1]))
        accounts = q.order_by(Account.code).limit(300).all()
    level_labels = {1: 'Section', 2: 'Groupe', 3: 'Chapitre', 4: 'Paragraphe', 5: 'Compte'}
    out = []
    for a in accounts:
        code = a.code or ''
        # format code with dashes if long
        if len(code) >= 11 and code.isdigit():
            code_fmt = f'{code[0:2]}-{code[2:4]}-{code[4:6]}-{code[6:8]}-{code[8:11]}'
        elif len(code) >= 8 and code.isdigit():
            code_fmt = '-'.join([code[i:i+2] for i in range(0, min(8, len(code)), 2)]) + (code[8:] and '-' + code[8:] or '')
        else:
            code_fmt = code
        out.append({
            'id': a.id,
            'code': code_fmt,
            'name': a.name or '',
            'level': getattr(a, 'level', None),
            'level_label': level_labels.get(getattr(a, 'level', None), ''),
        })
    return out

def _log_activity(card, action, user=None):
    """Enregistre une ligne d'historique pour Voir détails."""
    if not card or not action:
        return
    uid = (user.id if user is not None else (current_user.id if current_user.is_authenticated else None))
    db.session.add(CardActivity(card_id=card.id, user_id=uid, action=action))


def _notify_card(card, message):
    """Notifie les membres du tableau et de la carte (sauf l'auteur)."""
    try:
        ids = []
        board = card.list.board if card.list else None
        if board:
            ids.extend(m.user_id for m in BoardMember.query.filter_by(board_id=board.id).all())
        ids.extend(m.user_id for m in card.members)
        notify_users(ids, message, card_id=card.id, exclude_id=current_user.id)
    except Exception:
        pass


@projects_bp.route('/notifications')
@login_required
def list_notifications():
    items = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(30).all()
    return render_template('projects/notifications.html', items=items)


@projects_bp.route('/notifications/count')
@login_required
def notif_count():
    try:
        n = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    except Exception:
        n = 0
    return jsonify({'count': n})


@projects_bp.route('/notifications/read', methods=['POST'])
@login_required
def mark_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'ok': True})
    return redirect(url_for('projects.list_notifications'))


@projects_bp.route('/lists/<int:list_id>/cards', methods=['POST'])
@login_required
def add_card(list_id):
    try:
        lst = BoardList.query.get_or_404(list_id)
        title = (request.form.get('title') or '').strip()
        if not title:
            return jsonify({'ok': False, 'error': 'Titre requis'}), 400
        pos = lst.cards.count()
        card = Card(
            list_id=lst.id,
            title=title,
            position=pos,
            created_by_id=current_user.id,
        )
        db.session.add(card)
        db.session.flush()
        _log_activity(card, 'a créé la carte')
        db.session.commit()
        return jsonify({'ok': True, 'id': card.id, 'title': card.title})
    except Exception as e:
        db.session.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500


@projects_bp.route('/cards/<int:card_id>')
@login_required
def get_card(card_id):
    """JSON détail carte pour le modal."""
    try:
        card = Card.query.get_or_404(card_id)
        # Marquer les notifications de cette carte comme lues
        try:
            Notification.query.filter_by(user_id=current_user.id, card_id=card.id, is_read=False).update({'is_read': True})
            for c in (card.comments or []):
                if c.user_id != current_user.id and not getattr(c, 'is_read', True):
                    c.is_read = True
            db.session.commit()
        except Exception:
            db.session.rollback()
        return jsonify({
        'ok': True,
        'id': card.id,
        'title': card.title,
        'created_by_id': card.created_by_id,
        'created_by_name': card.created_by.display_name() if card.created_by else '',
        'description': card.description or '',
        'list_id': card.list_id,
        'list_name': card.list.name,
        'board_id': card.list.board_id,
        'start_date': _fmt_dt(card.start_date, card.start_time),
        'due_date': _fmt_dt(card.due_date, card.due_time),
        'completed_date': _fmt_dt(card.completed_date, card.completed_time),
        'cover_color': card.cover_color or '',
        'cover_attachment_id': card.cover_attachment_id,
        'cover_url': next((url_for('static', filename='uploads/cards/' + a.filename) for a in card.attachments if a.id == card.cover_attachment_id), ''),
        'boards': [{'id': b.id, 'name': b.name} for b in (
            Board.query.filter_by(is_archived=False).order_by(Board.name).all()
            if current_user.is_admin() else
            Board.query.join(BoardMember).filter(BoardMember.user_id == current_user.id, Board.is_archived.is_(False)).all()
        )],
        'is_overdue': card.is_overdue(),
        'members': [{'id': m.user_id, 'name': m.user.display_name() if m.user else ''} for m in card.members],
        'labels': [{'id': l.id, 'name': l.name, 'color': l.color, 'hex': l.color_hex()} for l in card.labels],
        'checklists': [{
            'id': cl.id,
            'title': cl.title,
            'items': [{'id': it.id, 'text': it.text, 'is_done': it.is_done,
                       'time': it.time_str or '', 'participants': it.participants or '',
                       'prerequisites': it.prerequisites or ''} for it in cl.items],
        } for cl in card.checklists],
        'comments': [{
            'id': c.id,
            'body': c.body,
            'user': c.user.display_name() if c.user else '—',
            'user_id': c.user_id,
            'date': c.created_at.strftime('%d/%m/%y %H:%M') if c.created_at else '',
            'day': c.created_at.strftime('%d/%m/%y') if c.created_at else '',
            'time': c.created_at.strftime('%H:%M') if c.created_at else '',
            'can_edit': bool(
                c.user_id == current_user.id
                and c.created_at
                and (datetime.utcnow() - c.created_at).total_seconds() <= 600
            ),
            'can_delete': bool(c.user_id == current_user.id or current_user.is_admin()),
            'is_read': bool(c.is_read),
            'reply_to': c.reply_to.body[:40] if c.reply_to else None,
            'reply_user': c.reply_to.user.display_name() if c.reply_to and c.reply_to.user else None,
        } for c in sorted(card.comments, key=lambda x: x.created_at or datetime.min)],
        'current_user_id': current_user.id,
        'board_name': card.list.board.name if card.list and card.list.board else '',
        'attachments': [{
            'id': a.id,
            'name': a.original_name or a.filename,
            'url': url_for('static', filename='uploads/cards/' + a.filename),
        } for a in card.attachments],
        'activities': [{
            'user': a.user.display_name() if a.user else '—',
            'action': a.action,
            'date': a.created_at.strftime('%d/%m/%y %H:%M') if a.created_at else '',
        } for a in CardActivity.query.filter_by(card_id=card.id).order_by(CardActivity.created_at.desc()).limit(20).all()],
        'budget_lines': [{
            'id': bl.id,
            'account_id': bl.account_id,
            'account_code': bl.account.code if bl.account else '',
            'account_name': bl.account.name if bl.account else '',
            'description': bl.description or '',
            'amount': float(bl.amount or 0),
            'currency': bl.currency or 'MGA',
            'kind': bl.kind or 'specifique',
        } for bl in card.budget_lines],
        'plan_accounts': _card_plan_accounts(card),

    })
    except Exception as e:
        db.session.rollback()
        return jsonify({'ok': False, 'error': str(e)[:300]}), 500


@projects_bp.route('/cards/<int:card_id>/update', methods=['POST'])
@login_required
def update_card(card_id):
    card = Card.query.get_or_404(card_id)
    data = request.get_json(silent=True) or request.form
    if 'title' in data:
        t = (data.get('title') or '').strip()
        if t:
            card.title = t
    if 'description' in data:
        card.description = data.get('description') or ''
    today = date.today()
    if 'start_date' in data:
        sd, st = _parse_date(data.get('start_date'))
        if sd and sd < today:
            return jsonify({'ok': False, 'error': 'La date de début ne peut pas être antérieure à aujourd\'hui.'}), 400
        card.start_date = sd
        card.start_time = st
    if 'due_date' in data:
        dd, dt = _parse_date(data.get('due_date'))
        if dd and dd < today:
            return jsonify({'ok': False, 'error': 'La date d\'échéance ne peut pas être antérieure à aujourd\'hui.'}), 400
        start = card.start_date
        if 'start_date' in data:
            start = _parse_date(data.get('start_date'))[0] or start
        if dd and start and start > dd:
            return jsonify({'ok': False, 'error': 'La date de début ne peut pas être après l\'échéance.'}), 400
        # Même jour : vérifier les heures
        if dd and start and start == dd:
            st = card.start_time or '00:00'
            if 'start_date' in data:
                _, st = _parse_date(data.get('start_date'))
                st = st or '00:00'
            if dt and st and st > dt:
                return jsonify({'ok': False, 'error': 'L\'heure d\'échéance ne peut pas être avant l\'heure de début.'}), 400
        card.due_date = dd
        card.due_time = dt
    if 'completed_date' in data:
        cd, ct = _parse_date(data.get('completed_date'))
        card.completed_date = cd
        card.completed_time = ct
    if 'cover_color' in data:
        card.cover_color = data.get('cover_color') or None
    _log_activity(card, 'a mis à jour la carte')
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/cards/<int:card_id>/move-board', methods=['POST'])
@login_required
def move_card_board(card_id):
    """Déplacer une carte vers un autre tableau (liste À faire)."""
    card = Card.query.get_or_404(card_id)
    data = request.get_json(silent=True) or request.form
    target_board_id = data.get('board_id')
    if not target_board_id:
        return jsonify({'ok': False, 'error': 'Tableau requis'}), 400
    target = Board.query.get_or_404(int(target_board_id))
    # Accès
    if not current_user.is_admin():
        if not BoardMember.query.filter_by(board_id=target.id, user_id=current_user.id).first():
            return jsonify({'ok': False, 'error': 'Accès refusé'}), 403
    dest = BoardList.query.filter_by(board_id=target.id, name='À faire', is_archived=False).first()
    if not dest:
        dest = BoardList.query.filter_by(board_id=target.id, is_archived=False).order_by(BoardList.position).first()
    if not dest:
        return jsonify({'ok': False, 'error': 'Aucune liste cible'}), 400
    card.list_id = dest.id
    card.position = dest.cards.count()
    db.session.commit()
    return jsonify({'ok': True, 'board_id': target.id, 'list_id': dest.id})


@projects_bp.route('/cards/<int:card_id>/cover', methods=['POST'])
@login_required
def set_cover(card_id):
    """Définir une pièce jointe comme couverture."""
    card = Card.query.get_or_404(card_id)
    data = request.get_json(silent=True) or request.form
    att_id = data.get('attachment_id')
    if not att_id:
        card.cover_attachment_id = None
    else:
        att = CardAttachment.query.get(int(att_id))
        if not att or att.card_id != card.id:
            return jsonify({'ok': False}), 400
        card.cover_attachment_id = att.id
        card.cover_color = None
    _log_activity(card, 'a changé la couverture')
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/cards/<int:card_id>/move', methods=['POST'])
@login_required
def move_card(card_id):
    """Déplacer une carte — admin, créateur du tableau ou manager."""
    card = Card.query.get_or_404(card_id)
    board = card.list.board if card.list else None
    if not _can_manage_board(board, current_user):
        return jsonify({'ok': False, 'error': 'Seul l\'administrateur, le créateur ou un manager du tableau peut changer l\'état de la carte.'}), 403
    data = request.get_json(silent=True) or request.form
    new_list_id = data.get('list_id')
    new_pos = data.get('position')
    if new_list_id:
        new_list_id = int(new_list_id)
        lst = BoardList.query.get_or_404(new_list_id)
        if lst.board_id != card.list.board_id:
            return jsonify({'ok': False, 'error': 'Board mismatch'}), 400
        card.list_id = new_list_id
        if lst.name == 'Terminé' and not card.completed_date:
            card.completed_date = date.today()
            card.completed_time = datetime.utcnow().strftime('%H:%M')
        elif lst.name != 'Terminé':
            card.completed_date = None
        _log_activity(card, f'a déplacé la carte vers {lst.name}')
        _notify_card(card, f'{current_user.display_name()} a déplacé « {card.title} » vers {lst.name}')
    if new_pos is not None:
        card.position = int(new_pos)
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/cards/<int:card_id>/budget', methods=['POST'])
@login_required
def add_card_budget(card_id):
    card = Card.query.get_or_404(card_id)
    data = request.get_json(silent=True) or request.form
    account_id = data.get('account_id')
    if not account_id:
        return jsonify({'ok': False, 'error': 'Compte requis'}), 400
    account_id = int(account_id)
    # Vérifier que l'utilisateur a accès à ce compte
    if not current_user.is_admin() and not current_user.has_account(account_id):
        return jsonify({'ok': False, 'error': 'Compte non autorisé'}), 403
    bl = CardBudgetLine(
        card_id=card.id,
        account_id=account_id,
        description=(data.get('description') or '').strip(),
        amount=data.get('amount') or 0,
        currency=data.get('currency') or 'MGA',
        kind=(data.get('kind') or 'specifique'),
    )
    db.session.add(bl)
    db.session.commit()
    return jsonify({'ok': True, 'id': bl.id})


@projects_bp.route('/card-budget/<int:line_id>', methods=['DELETE', 'POST'])
@login_required
def delete_card_budget(line_id):
    bl = CardBudgetLine.query.get_or_404(line_id)
    db.session.delete(bl)
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/cards/<int:card_id>/request-delete', methods=['POST'])
@login_required
def request_delete_card(card_id):
    """Admin / créateur / gestionnaire : suppression directe.
    Autres membres : demande au créateur du tableau."""
    card = Card.query.get_or_404(card_id)
    board = card.list.board if card.list else None
    if not board:
        return jsonify({'ok': False, 'error': 'Carte sans tableau', 'message': 'Carte sans tableau'}), 400

    can_direct = False
    try:
        can_direct = bool(_can_manage_board(board, current_user))
    except Exception:
        can_direct = False
    # Filet de sécurité admin
    if not can_direct and getattr(current_user, 'is_admin', lambda: False)():
        can_direct = True
    if not can_direct and board.created_by_id == current_user.id:
        can_direct = True

    if can_direct:
        title = card.title
        try:
            # Nettoyer les dépendances sans cascade ORM explicite
            CardActivity.query.filter_by(card_id=card.id).delete(synchronize_session=False)
            CardDeleteRequest.query.filter_by(card_id=card.id).delete(synchronize_session=False)
            try:
                Notification.query.filter_by(card_id=card.id).delete(synchronize_session=False)
            except Exception:
                pass
            # Commentaires : casser les self-FK reply_to avant suppression cascade
            try:
                for c in CardComment.query.filter_by(card_id=card.id).all():
                    c.reply_to_id = None
                db.session.flush()
            except Exception:
                pass
            db.session.delete(card)
            db.session.commit()
            return jsonify({'ok': True, 'deleted': True, 'message': f'Carte « {title} » supprimée.'})
        except Exception as e:
            db.session.rollback()
            return jsonify({'ok': False, 'error': str(e), 'message': f'Suppression impossible : {e}'}), 500

    # Sinon créer une demande
    existing = CardDeleteRequest.query.filter_by(card_id=card.id, status='pending').first()
    if existing:
        return jsonify({'ok': True, 'pending': True, 'message': 'Demande déjà en cours.'})
    req = CardDeleteRequest(card_id=card.id, requested_by_id=current_user.id, status='pending')
    db.session.add(req)
    if board and board.created_by_id:
        notify_users([board.created_by_id], f'{current_user.full_name} demande de supprimer « {card.title} » ({card.list.name if card.list else ""})', card_id=card.id, exclude_id=current_user.id)
    db.session.commit()
    return jsonify({'ok': True, 'pending': True, 'message': 'Demande envoyée au créateur du tableau.'})


@projects_bp.route('/delete-requests/<int:req_id>/decide', methods=['POST'])
@login_required
def decide_delete_request(req_id):
    req = CardDeleteRequest.query.get_or_404(req_id)
    card = Card.query.get(req.card_id)
    board = card.list.board if card and card.list else None
    if not board or (not current_user.is_admin() and board.created_by_id != current_user.id):
        abort(403)
    data = request.get_json(silent=True) or request.form
    decision = data.get('decision')  # accept | refuse
    req.status = 'accepted' if decision == 'accept' else 'refused'
    req.decided_at = datetime.utcnow()
    req.decided_by_id = current_user.id
    if decision == 'accept' and card:
        db.session.delete(card)
    db.session.commit()
    return jsonify({'ok': True, 'status': req.status})
    card = Card.query.get_or_404(card_id)
    card.is_archived = True
    db.session.commit()
    return jsonify({'ok': True})


# ─── Members ─────────────────────────────────────────────
@projects_bp.route('/cards/<int:card_id>/members', methods=['POST'])
@login_required
def toggle_member(card_id):
    card = Card.query.get_or_404(card_id)
    data = request.get_json(silent=True) or request.form
    # Bulk set from popup
    if 'user_ids' in data:
        ids = [int(x) for x in (data.get('user_ids') or [])]
        current = {m.user_id for m in card.members}
        for uid in ids:
            if uid not in current:
                db.session.add(CardMember(card_id=card.id, user_id=uid))
                notify_users([uid], f'{current_user.full_name} vous a ajouté à « {card.title} »', card_id=card.id, exclude_id=current_user.id)
        for m in list(card.members):
            if m.user_id not in ids:
                db.session.delete(m)
        db.session.commit()
        return jsonify({'ok': True})
    # Toggle single (legacy)
    user_id = int(data.get('user_id') or 0)
    if not user_id:
        return jsonify({'ok': False}), 400
    existing = CardMember.query.filter_by(card_id=card.id, user_id=user_id).first()
    if existing:
        db.session.delete(existing)
        added = False
    else:
        db.session.add(CardMember(card_id=card.id, user_id=user_id))
        added = True
        notify_users([user_id], f'{current_user.full_name} vous a ajouté à « {card.title} »', card_id=card.id, exclude_id=current_user.id)
    db.session.commit()
    return jsonify({'ok': True, 'added': added})


# ─── Labels ──────────────────────────────────────────────
@projects_bp.route('/cards/<int:card_id>/labels', methods=['POST'])
@login_required
def add_label(card_id):
    card = Card.query.get_or_404(card_id)
    data = request.get_json(silent=True) or request.form
    name = (data.get('name') or '').strip() or ''
    color = data.get('color') or 'blue'
    if color not in LABEL_COLORS:
        color = 'blue'
    # Pas de doublon de couleur sur la même carte
    if CardLabel.query.filter_by(card_id=card.id, color=color).first():
        return jsonify({'ok': False, 'error': 'Couleur déjà utilisée.'}), 400
    if name and CardLabel.query.filter_by(card_id=card.id, name=name).first():
        return jsonify({'ok': False, 'error': 'Nom déjà utilisé.'}), 400
    lab = CardLabel(card_id=card.id, name=name, color=color)
    db.session.add(lab)
    _log_activity(card, f"a ajouté l'étiquette {name or color}")
    db.session.commit()
    return jsonify({'ok': True, 'id': lab.id, 'name': lab.name, 'color': lab.color, 'hex': lab.color_hex()})


@projects_bp.route('/labels/<int:label_id>', methods=['DELETE', 'POST'])
@login_required
def delete_label(label_id):
    lab = CardLabel.query.get_or_404(label_id)
    db.session.delete(lab)
    db.session.commit()
    return jsonify({'ok': True})


# ─── Checklists ──────────────────────────────────────────
@projects_bp.route('/cards/<int:card_id>/checklists', methods=['POST'])
@login_required
def add_checklist(card_id):
    card = Card.query.get_or_404(card_id)
    title = (request.form.get('title') or (request.get_json(silent=True) or {}).get('title') or 'Checklist').strip()
    pos = len(card.checklists)
    cl = CardChecklist(card_id=card.id, title=title, position=pos)
    db.session.add(cl)
    _log_activity(card, f'a ajouté la checklist {title}')
    db.session.commit()
    return jsonify({'ok': True, 'id': cl.id, 'title': cl.title})


@projects_bp.route('/checklists/<int:cl_id>/rename', methods=['POST'])
@login_required
def rename_checklist(cl_id):
    cl = CardChecklist.query.get_or_404(cl_id)
    data = request.get_json(silent=True) or request.form
    title = (data.get('title') or '').strip()
    if title:
        cl.title = title
        db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/checklists/<int:cl_id>/delete', methods=['POST'])
@login_required
def delete_checklist(cl_id):
    cl = CardChecklist.query.get_or_404(cl_id)
    db.session.delete(cl)
    db.session.commit()
    return jsonify({'ok': True})


@projects_bp.route('/checklists/<int:cl_id>/items', methods=['POST'])
@login_required
def add_checklist_item(cl_id):
    cl = CardChecklist.query.get_or_404(cl_id)
    text = (request.form.get('text') or (request.get_json(silent=True) or {}).get('text') or '').strip()
    data = request.get_json(silent=True) or request.form
    if not text:
        return jsonify({'ok': False}), 400
    pos = len(cl.items)
    it = CardChecklistItem(
        checklist_id=cl.id, text=text, position=pos,
        time_str=(data.get('time') or '').strip() or None,
        participants=(data.get('participants') or '').strip() or None,
        prerequisites=(data.get('prerequisites') or '').strip() or None,
    )
    db.session.add(it)
    db.session.commit()
    return jsonify({'ok': True, 'id': it.id, 'text': it.text})


@projects_bp.route('/checklist-items/<int:item_id>/toggle', methods=['POST'])
@login_required
def toggle_checklist_item(item_id):
    it = CardChecklistItem.query.get_or_404(item_id)
    it.is_done = not it.is_done
    db.session.commit()
    return jsonify({'ok': True, 'is_done': it.is_done})


@projects_bp.route('/checklist-items/<int:item_id>/update', methods=['POST'])
@login_required
def update_checklist_item(item_id):
    it = CardChecklistItem.query.get_or_404(item_id)
    data = request.get_json(silent=True) or {}
    if data.get('text'):
        it.text = data['text']
    if 'time' in data:
        it.time = data['time']
    if 'participants' in data:
        it.participants = data['participants']
    if 'prerequisites' in data:
        it.prerequisites = data['prerequisites']
    db.session.commit()
    return jsonify({'ok': True})

@projects_bp.route('/checklist-items/<int:item_id>', methods=['DELETE', 'POST'])
@login_required
def delete_checklist_item(item_id):
    it = CardChecklistItem.query.get_or_404(item_id)
    if request.method == 'POST' and request.form.get('_action') != 'delete' and not request.headers.get('X-Requested-With'):
        # allow POST with toggle only via dedicated route
        pass
    db.session.delete(it)
    db.session.commit()
    return jsonify({'ok': True})


# ─── Comments ────────────────────────────────────────────
@projects_bp.route('/cards/<int:card_id>/comments', methods=['POST'])
@login_required
def add_comment(card_id):
    card = Card.query.get_or_404(card_id)
    data = request.get_json(silent=True) or {}
    body = (request.form.get('body') or data.get('body') or '').strip()
    if not body:
        return jsonify({'ok': False}), 400
    reply_to = data.get('reply_to_id')
    c = CardComment(card_id=card.id, user_id=current_user.id, body=body, reply_to_id=int(reply_to) if reply_to else None)
    db.session.add(c)
    db.session.add(CardActivity(card_id=card.id, user_id=current_user.id, action='a commenté'))
    _notify_card(card, f'{current_user.full_name} a commenté « {card.title} »')
    db.session.commit()
    return jsonify({'ok': True, 'id': c.id})


@projects_bp.route('/comments/<int:comment_id>', methods=['POST', 'PUT', 'DELETE'])
@login_required
def edit_or_delete_comment(comment_id):
    """Modifier (auteur, < 10 min) ou supprimer (auteur) un message de carte."""
    c = CardComment.query.get_or_404(comment_id)
    if c.user_id != current_user.id and not current_user.is_admin():
        return jsonify({'ok': False, 'error': 'Non autorisé'}), 403
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or request.args.get('action') or '').lower()
    # DELETE
    if request.method == 'DELETE' or action == 'delete':
        db.session.delete(c)
        db.session.commit()
        return jsonify({'ok': True})
    # EDIT — 10 minutes
    if action == 'edit' or request.method in ('POST', 'PUT'):
        if c.created_at:
            age = (datetime.utcnow() - c.created_at).total_seconds()
            if age > 600 and not current_user.is_admin():
                return jsonify({'ok': False, 'error': 'Délai de modification dépassé (10 min).'}), 400
        body = (data.get('body') or '').strip()
        if not body:
            return jsonify({'ok': False, 'error': 'Message vide'}), 400
        c.body = body
        db.session.commit()
        return jsonify({'ok': True})
    return jsonify({'ok': False}), 400


# ─── Attachments ─────────────────────────────────────────
@projects_bp.route('/cards/<int:card_id>/attachments', methods=['POST'])
@login_required
def add_attachment(card_id):
    card = Card.query.get_or_404(card_id)
    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify({'ok': False, 'error': 'Fichier manquant'}), 400
    upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'cards')
    os.makedirs(upload_dir, exist_ok=True)
    original = secure_filename(f.filename)
    ext = os.path.splitext(original)[1]
    stored = f'{uuid.uuid4().hex}{ext}'
    f.save(os.path.join(upload_dir, stored))
    att = CardAttachment(
        card_id=card.id,
        filename=stored,
        original_name=original,
        created_by_id=current_user.id,
    )
    db.session.add(att)
    _log_activity(card, f'a joint {original}')
    db.session.commit()
    return jsonify({
        'ok': True,
        'id': att.id,
        'name': original,
        'url': url_for('static', filename='uploads/cards/' + stored),
    })


# ─── Boîte de réception ─────────────────────────────────
@projects_bp.route('/inbox')
@login_required
def inbox():
    """Cartes non classées (list_id is None)."""
    items = (
        Card.query
        .filter(Card.list_id.is_(None), Card.is_archived.is_(False))
        .order_by(Card.created_at.desc())
        .all()
    )
    boards = Board.query.filter_by(is_archived=False).order_by(Board.name).all()
    board_lists = {}
    for b in boards:
        board_lists[b.id] = [
            {'id': l.id, 'name': l.name}
            for l in b.lists.filter_by(is_archived=False).order_by(BoardList.position).all()
        ]
    return render_template(
        'projects/inbox.html',
        items=items,
        boards=boards,
        board_lists=board_lists,
    )


@projects_bp.route('/inbox', methods=['POST'])
@login_required
def inbox_add():
    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Titre obligatoire.', 'danger')
        return redirect(url_for('projects.inbox'))
    card = Card(
        list_id=None,
        title=title,
        description=(request.form.get('description') or '').strip() or None,
        created_by_id=current_user.id,
        position=0,
    )
    db.session.add(card)
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'ok': True, 'id': card.id})
    return redirect(url_for('projects.inbox'))


@projects_bp.route('/inbox/<int:card_id>/move', methods=['POST'])
@login_required
def inbox_move(card_id):
    """Envoyer une carte de la réception vers une liste d'un tableau."""
    card = Card.query.get_or_404(card_id)
    if card.list_id is not None:
        return jsonify({'ok': False, 'error': 'Déjà classée'}), 400
    data = request.get_json(silent=True) or request.form
    list_id = data.get('list_id')
    if not list_id:
        return jsonify({'ok': False, 'error': 'Liste requise'}), 400
    lst = BoardList.query.get_or_404(int(list_id))
    card.list_id = lst.id
    card.position = lst.cards.count()
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({
            'ok': True,
            'board_id': lst.board_id,
            'redirect': url_for('projects.view_board', board_id=lst.board_id),
        })
    flash('Carte envoyée vers le tableau.', 'success')
    return redirect(url_for('projects.view_board', board_id=lst.board_id))


@projects_bp.route('/inbox/<int:card_id>/dismiss', methods=['POST'])
@login_required
def inbox_dismiss(card_id):
    card = Card.query.get_or_404(card_id)
    card.is_archived = True
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'ok': True})
    return redirect(url_for('projects.inbox'))




# ─── Tableau de bord (dashboard) ─────────────────────────
@projects_bp.route('/<int:board_id>/dashboard')
@login_required
def board_dashboard(board_id):
    """Vue tableau de bord type Trello : graphiques par liste, échéance, membre, étiquette."""
    from datetime import date, timedelta
    board = Board.query.get_or_404(board_id)
    lists = board.lists.filter_by(is_archived=False).order_by(BoardList.position).all()

    # Collect active cards
    all_cards = []
    for lst in lists:
        for c in lst.active_cards():
            all_cards.append(c)

    today = date.today()
    in_7 = today + timedelta(days=7)

    # 1) Par liste
    by_list_labels = [lst.name for lst in lists]
    by_list_counts = [len(lst.active_cards()) for lst in lists]

    # 2) Par date limite
    completed = 0  # cards in list named Terminé
    due_soon = 0
    due_now = 0
    overdue = 0
    no_date = 0
    termine_names = {'terminé', 'terminee', 'terminée', 'done', 'fini'}
    for c in all_cards:
        list_name = (c.list.name or '').strip().lower()
        if list_name in termine_names:
            completed += 1
            continue
        if not c.due_date:
            no_date += 1
        elif c.due_date < today:
            overdue += 1
        elif c.due_date <= in_7:
            due_soon += 1
        else:
            due_now += 1  # échéance plus loin
    by_due_labels = ['Complétées', 'Dû prochainement', 'Échéance à venir', 'En retard', 'Aucune date']
    by_due_counts = [completed, due_soon, due_now, overdue, no_date]
    by_due_colors = ['#61bd4f', '#f2d600', '#ff9f1a', '#eb5a46', '#c1c7d0']

    # 3) Par membre
    member_map = {}  # name -> count
    unassigned = 0
    for c in all_cards:
        if not c.members:
            unassigned += 1
        else:
            for m in c.members:
                name = m.user.full_name if m.user else '?'
                member_map[name] = member_map.get(name, 0) + 1
    if unassigned:
        member_map['Non attribué'] = unassigned
    by_member_labels = list(member_map.keys()) or ['—']
    by_member_counts = list(member_map.values()) or [0]

    # 4) Par étiquette
    label_map = {}  # (name or color) -> count
    for c in all_cards:
        if not c.labels:
            continue
        for lab in c.labels:
            key = lab.name.strip() if lab.name and lab.name.strip() else lab.color
            label_map[key] = label_map.get(key, 0) + 1
    by_label_labels = list(label_map.keys()) or ['Aucune']
    by_label_counts = list(label_map.values()) or [0]
    # colors for labels chart
    color_lookup = CardLabel.COLORS
    by_label_colors = []
    for key in by_label_labels:
        by_label_colors.append(color_lookup.get(key, '#5e6c84'))

    return render_template(
        'projects/dashboard.html',
        board=board,
        total_cards=len(all_cards),
        by_list_labels=by_list_labels,
        by_list_counts=by_list_counts,
        by_due_labels=by_due_labels,
        by_due_counts=by_due_counts,
        by_due_colors=by_due_colors,
        by_member_labels=by_member_labels,
        by_member_counts=by_member_counts,
        by_label_labels=by_label_labels,
        by_label_counts=by_label_counts,
        by_label_colors=by_label_colors,
    )




def _timeline_card_span(card):
    """Retourne (start, end) pour le chronogramme.
    - début + échéance → barre de début à échéance (inclus)
    - seulement échéance → un jour sur l'échéance
    - seulement début → un jour sur le début
    """
    from datetime import date
    start = card.start_date
    end = card.due_date
    if start and end:
        if end < start:
            start, end = end, start
        return start, end
    if end:
        return end, end
    if start:
        return start, start
    return None, None


def _build_timeline_payload(card_rows):
    """card_rows: list of dicts with keys already filled except left/width.
    Returns (cards, days, today).
    """
    from datetime import date, timedelta
    today = date.today()
    cards = [c for c in card_rows if c.get('start') and c.get('end')]
    if cards:
        all_dates = []
        for c in cards:
            all_dates.append(date.fromisoformat(c['start']))
            all_dates.append(date.fromisoformat(c['end']))
        range_start = min(all_dates) - timedelta(days=3)
        range_end = max(all_dates) + timedelta(days=7)
    else:
        range_start = today - timedelta(days=7)
        range_end = today + timedelta(days=21)
    if (range_end - range_start).days > 60:
        range_end = range_start + timedelta(days=60)

    days = []
    d = range_start
    while d <= range_end:
        days.append({
            'iso': d.isoformat(),
            'label': d.strftime('%d/%m'),
            'dow': ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim'][d.weekday()],
            'is_today': d == today,
            'weekend': d.weekday() >= 5,
        })
        d += timedelta(days=1)

    day_w = 48  # px, doit matcher le CSS .tl-day
    for c in cards:
        s = date.fromisoformat(c['start'])
        e = date.fromisoformat(c['end'])
        # clamp dans la fenêtre visible
        if e < range_start or s > range_end:
            c['left_px'] = 0
            c['width_px'] = 0
            c['hidden'] = True
            continue
        s_vis = max(s, range_start)
        e_vis = min(e, range_end)
        left_days = (s_vis - range_start).days
        span_days = max(1, (e_vis - s_vis).days + 1)
        c['left_px'] = left_days * day_w
        c['width_px'] = span_days * day_w
        c['hidden'] = False
        # % conservés pour compat éventuelle
        total = max(len(days), 1)
        c['left'] = round(left_days / total * 100, 2)
        c['width'] = round(span_days / total * 100, 2)

    return cards, days, today, range_start, day_w


# ─── Chronogramme (timeline) ─────────────────────────────
@projects_bp.route('/<int:board_id>/timeline')
@login_required
def board_timeline(board_id):
    """Vue chronogramme : cartes avec dates sur une frise."""
    from datetime import date
    board = Board.query.get_or_404(board_id)
    lists = board.lists.filter_by(is_archived=False).order_by(BoardList.position).all()

    rows = []
    for lst in lists:
        for c in lst.active_cards():
            start, end = _timeline_card_span(c)
            if not start:
                continue
            rows.append({
                'id': c.id,
                'title': c.title,
                'list_name': lst.name,
                'start': start.isoformat(),
                'end': end.isoformat(),
                'start_fmt': start.strftime('%d/%m/%y'),
                'end_fmt': end.strftime('%d/%m/%y'),
                'overdue': bool(c.due_date and c.due_date < date.today()),
                'cover': c.cover_color or '',
                'has_start': bool(c.start_date),
                'has_due': bool(c.due_date),
            })

    cards, days, today, range_start, day_w = _build_timeline_payload(rows)
    return render_template(
        'projects/timeline.html',
        board=board,
        cards=cards,
        days=days,
        today=today,
        day_w=day_w,
        is_global=False,
    )

# ─── Chronogramme global ─────────────────────────────────
@projects_bp.route('/timeline')
@login_required
def global_timeline():
    """Chronogramme global : toutes les cartes accessibles avec dates."""
    from datetime import date
    if current_user.is_admin():
        boards = Board.query.filter_by(is_archived=False).order_by(Board.name).all()
    else:
        board_ids = [m.board_id for m in BoardMember.query.filter_by(user_id=current_user.id).all()]
        boards = (
            Board.query.filter(Board.id.in_(board_ids), Board.is_archived.is_(False)).order_by(Board.name).all()
            if board_ids else []
        )
    rows = []
    for board in boards:
        lists = board.lists.filter_by(is_archived=False).order_by(BoardList.position).all()
        for lst in lists:
            for c in lst.active_cards():
                start, end = _timeline_card_span(c)
                if not start:
                    continue
                rows.append({
                    'id': c.id,
                    'title': c.title,
                    'board_id': board.id,
                    'board_name': board.name,
                    'list_name': lst.name,
                    'start': start.isoformat(),
                    'end': end.isoformat(),
                    'start_fmt': start.strftime('%d/%m/%y'),
                    'end_fmt': end.strftime('%d/%m/%y'),
                    'overdue': bool(c.due_date and c.due_date < date.today()),
                    'cover': c.cover_color or '',
                    'has_start': bool(c.start_date),
                    'has_due': bool(c.due_date),
                })

    cards, days, today, range_start, day_w = _build_timeline_payload(rows)

    class _B:
        name = 'Tous les tableaux'
        id = 0
    return render_template(
        'projects/timeline.html',
        board=_B(),
        cards=cards,
        days=days,
        today=today,
        day_w=day_w,
        is_global=True,
    )


# ─── Mes cartes ──────────────────────────────────────────
@projects_bp.route('/my-cards')
@login_required
def my_cards():
    """Cartes où l'utilisateur courant est membre, ou créées par lui."""
    memberships = CardMember.query.filter_by(user_id=current_user.id).all()
    card_ids = set(m.card_id for m in memberships)
    created = Card.query.filter_by(created_by_id=current_user.id, is_archived=False).all()
    for c in created:
        if c.list_id:
            card_ids.add(c.id)
    cards = []
    if card_ids:
        cards = (
            Card.query
            .filter(Card.id.in_(list(card_ids)), Card.is_archived.is_(False), Card.list_id.isnot(None))
            .order_by(Card.due_date.asc(), Card.updated_at.desc())
            .all()
        )
    return render_template('projects/my_cards.html', cards=cards)


# ─── Échéancier ──────────────────────────────────────────
@projects_bp.route('/echeancier')
@login_required
def echeancier():
    """Liste des échéances (cartes avec due_date), triées, avec retards / à venir."""
    from datetime import date, timedelta
    today = date.today()
    if current_user.is_admin():
        boards = Board.query.filter_by(is_archived=False).all()
    else:
        board_ids = [m.board_id for m in BoardMember.query.filter_by(user_id=current_user.id).all()]
        boards = Board.query.filter(Board.id.in_(board_ids), Board.is_archived.is_(False)).all() if board_ids else []

    overdue, today_list, week, later = [], [], [], []
    for board in boards:
        for lst in board.lists.filter_by(is_archived=False).all():
            for c in lst.active_cards():
                if not c.due_date:
                    continue
                item = {
                    'id': c.id,
                    'title': c.title,
                    'board_id': board.id,
                    'board_name': board.name,
                    'list_name': lst.name,
                    'due': c.due_date,
                    'due_fmt': c.due_date.strftime('%d/%m/%y'),
                    'due_time': c.due_time.strftime('%H:%M') if c.due_time else '',
                }
                if c.due_date < today:
                    overdue.append(item)
                elif c.due_date == today:
                    today_list.append(item)
                elif c.due_date <= today + timedelta(days=7):
                    week.append(item)
                else:
                    later.append(item)
    overdue.sort(key=lambda x: x['due'])
    today_list.sort(key=lambda x: x['due'])
    week.sort(key=lambda x: x['due'])
    later.sort(key=lambda x: x['due'])
    return render_template(
        'projects/echeancier.html',
        overdue=overdue,
        today_list=today_list,
        week=week,
        later=later,
        today=today,
    )


# ─── Calendrier des échéances ────────────────────────────
@projects_bp.route('/calendar')
@login_required
def calendar():
    """Vue calendrier simple : cartes avec due_date sur le mois courant (ou ?month=YYYY-MM)."""
    from calendar import monthcalendar
    q = request.args.get('month')  # YYYY-MM
    today = date.today()
    if q:
        try:
            y, m = map(int, q.split('-'))
            ref = date(y, m, 1)
        except Exception:
            ref = date(today.year, today.month, 1)
    else:
        ref = date(today.year, today.month, 1)

    # previous / next month
    if ref.month == 1:
        prev_m = date(ref.year - 1, 12, 1)
    else:
        prev_m = date(ref.year, ref.month - 1, 1)
    if ref.month == 12:
        next_m = date(ref.year + 1, 1, 1)
    else:
        next_m = date(ref.year, ref.month + 1, 1)

    # last day of month
    if ref.month == 12:
        end = date(ref.year + 1, 1, 1) - timedelta(days=1)
    else:
        end = date(ref.year, ref.month + 1, 1) - timedelta(days=1)

    cards = (
        Card.query
        .join(BoardList, Card.list_id == BoardList.id)
        .filter(
            Card.is_archived.is_(False),
            Card.list_id.isnot(None),
            BoardList.name != 'En cours',  # En cours n'apparaît pas
            Card.due_date.isnot(None),
            Card.due_date >= ref,
            Card.due_date <= end,
        )
        .order_by(Card.due_date)
        .all()
    )
    by_day = {}
    for c in cards:
        d = c.due_date.day
        by_day.setdefault(d, []).append(c)

    weeks = monthcalendar(ref.year, ref.month)
    month_label = f"{ref.month:02d}/{ref.year}"

    return render_template(
        'projects/calendar.html',
        weeks=weeks,
        by_day=by_day,
        ref=ref,
        today=today,
        prev_m=prev_m,
        next_m=next_m,
        month_label=month_label,
    )


# ─── Dupliquer une carte ─────────────────────────────────
@projects_bp.route('/cards/<int:card_id>/duplicate', methods=['POST'])
@login_required
def duplicate_card(card_id):
    """Copie tout sauf la conversation ; place la copie dans la liste Clipboard du tableau."""
    src = Card.query.get_or_404(card_id)
    if src.list_id is None or not src.list:
        return jsonify({'ok': False, 'error': 'Carte inbox'}), 400
    board = src.list.board
    # Liste Clipboard (créée si absente)
    clip = BoardList.query.filter_by(board_id=board.id, name='Clipboard').first()
    if not clip:
        max_pos = db.session.query(db.func.max(BoardList.position)).filter_by(board_id=board.id).scalar() or 0
        clip = BoardList(board_id=board.id, name='Clipboard', position=max_pos + 1)
        db.session.add(clip)
        db.session.flush()
    pos = clip.cards.count()
    new_card = Card(
        list_id=clip.id,
        title=src.title + ' (copie)',
        description=src.description,
        position=pos,
        start_date=src.start_date,
        due_date=src.due_date,
        cover_color=src.cover_color,
        created_by_id=current_user.id,
    )
    db.session.add(new_card)
    db.session.flush()
    for lab in src.labels:
        db.session.add(CardLabel(card_id=new_card.id, name=lab.name, color=lab.color))
    for m in src.members:
        db.session.add(CardMember(card_id=new_card.id, user_id=m.user_id))
    for cl in src.checklists:
        ncl = CardChecklist(card_id=new_card.id, title=cl.title, position=cl.position)
        db.session.add(ncl)
        db.session.flush()
        for it in cl.items:
            db.session.add(CardChecklistItem(
                checklist_id=ncl.id, text=it.text, is_done=False, position=it.position,
                time_str=it.time_str, participants=it.participants, prerequisites=it.prerequisites,
            ))
    # PJ : référence les mêmes fichiers (copie métadonnée) + remap couverture
    cover_map = {}
    for att in src.attachments:
        na = CardAttachment(
            card_id=new_card.id,
            filename=att.filename,
            original_name=att.original_name,
            created_by_id=current_user.id,
        )
        db.session.add(na)
        db.session.flush()
        cover_map[att.id] = na.id
    if src.cover_attachment_id and src.cover_attachment_id in cover_map:
        new_card.cover_attachment_id = cover_map[src.cover_attachment_id]
    else:
        new_card.cover_attachment_id = None
    # PAS de copie des commentaires (conversation exclue)
    _log_activity(new_card, f'a été dupliquée depuis « {src.title} »')
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({'ok': True, 'id': new_card.id, 'title': new_card.title, 'list': 'Clipboard'})
    return redirect(url_for('projects.view_board', board_id=board.id))
