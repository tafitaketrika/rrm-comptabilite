from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app import db
from app.models.project import Board, BoardList, Card
from app.models.entry import JournalEntry

archives_bp = Blueprint('archives', __name__)


@archives_bp.route('/')
@login_required
def index():
    if not (current_user.is_admin() or current_user.has_module('projects') or current_user.has_module('journal')):
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('main.dashboard'))

    tab = request.args.get('tab') or 'cartes'

    archived_cards = (
        Card.query.filter_by(is_archived=True)
        .order_by(Card.updated_at.desc())
        .limit(100)
        .all()
    )
    archived_boards = (
        Board.query.filter_by(is_archived=True)
        .order_by(Board.id.desc())
        .limit(50)
        .all()
    )
    cancelled_entries = (
        JournalEntry.query.filter_by(status='cancelled')
        .order_by(JournalEntry.entry_date.desc())
        .limit(100)
        .all()
    )

    return render_template(
        'archives/index.html',
        tab=tab,
        archived_cards=archived_cards,
        archived_boards=archived_boards,
        cancelled_entries=cancelled_entries,
    )


@archives_bp.route('/cards/<int:card_id>/restore', methods=['POST'])
@login_required
def restore_card(card_id):
    if not current_user.is_admin():
        flash('Réservé à l’administrateur.', 'warning')
        return redirect(url_for('archives.index'))
    card = Card.query.get_or_404(card_id)
    card.is_archived = False
    db.session.commit()
    flash('Carte restaurée.', 'success')
    return redirect(url_for('archives.index', tab='cartes'))


@archives_bp.route('/boards/<int:board_id>/restore', methods=['POST'])
@login_required
def restore_board(board_id):
    if not current_user.is_admin():
        flash('Réservé à l’administrateur.', 'warning')
        return redirect(url_for('archives.index'))
    board = Board.query.get_or_404(board_id)
    board.is_archived = False
    db.session.commit()
    flash('Tableau restauré.', 'success')
    return redirect(url_for('archives.index', tab='tableaux'))
