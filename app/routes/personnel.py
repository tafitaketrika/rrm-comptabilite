from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app import db
from app.models.personnel import Personnel
from app.models.user import User

personnel_bp = Blueprint('personnel', __name__)


def _can_manage():
    return current_user.is_admin() or current_user.has_module('personnel')


@personnel_bp.route('/')
@login_required
def list_personnel():
    if not (current_user.is_admin() or current_user.has_module('personnel') or current_user.has_module('projects')):
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('main.dashboard'))
    q = (request.args.get('q') or '').strip()
    status = request.args.get('status') or ''
    query = Personnel.query
    if q:
        like = f'%{q}%'
        query = query.filter(
            db.or_(
                Personnel.full_name.ilike(like),
                Personnel.nickname.ilike(like),
                Personnel.matricule.ilike(like),
                Personnel.position.ilike(like),
            )
        )
    if status:
        query = query.filter_by(status=status)
    items = query.order_by(Personnel.full_name).all()
    return render_template('personnel/list.html', items=items, q=q, status=status)


@personnel_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new_personnel():
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('personnel.list_personnel'))
    if request.method == 'POST':
        p = Personnel(
            full_name=(request.form.get('full_name') or '').strip(),
            nickname=(request.form.get('nickname') or '').strip() or None,
            matricule=(request.form.get('matricule') or '').strip() or None,
            position=(request.form.get('position') or '').strip() or None,
            department=(request.form.get('department') or '').strip() or None,
            phone=(request.form.get('phone') or '').strip() or None,
            email=(request.form.get('email') or '').strip() or None,
            status=request.form.get('status') or 'actif',
            notes=(request.form.get('notes') or '').strip() or None,
        )
        hire = (request.form.get('hire_date') or '').strip()
        if hire:
            try:
                # jj/mm/aa
                parts = hire.replace('-', '/').split('/')
                if len(parts) == 3:
                    d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
                    if y < 100:
                        y += 2000
                    p.hire_date = datetime(y, m, d).date()
            except Exception:
                pass
        uid = request.form.get('user_id')
        if uid and uid.isdigit():
            p.user_id = int(uid)
        if not p.full_name:
            flash('Le nom complet est obligatoire.', 'danger')
            return render_template('personnel/form.html', item=p, users=User.query.filter_by(is_active=True).all())
        db.session.add(p)
        db.session.commit()
        flash('Fiche personnel créée.', 'success')
        return redirect(url_for('personnel.list_personnel'))
    return render_template('personnel/form.html', item=None, users=User.query.filter_by(is_active=True).all())


@personnel_bp.route('/<int:pid>/edit', methods=['GET', 'POST'])
@login_required
def edit_personnel(pid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('personnel.list_personnel'))
    p = Personnel.query.get_or_404(pid)
    if request.method == 'POST':
        p.full_name = (request.form.get('full_name') or '').strip()
        p.nickname = (request.form.get('nickname') or '').strip() or None
        p.matricule = (request.form.get('matricule') or '').strip() or None
        p.position = (request.form.get('position') or '').strip() or None
        p.department = (request.form.get('department') or '').strip() or None
        p.phone = (request.form.get('phone') or '').strip() or None
        p.email = (request.form.get('email') or '').strip() or None
        p.status = request.form.get('status') or 'actif'
        p.notes = (request.form.get('notes') or '').strip() or None
        hire = (request.form.get('hire_date') or '').strip()
        if hire:
            try:
                parts = hire.replace('-', '/').split('/')
                if len(parts) == 3:
                    d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
                    if y < 100:
                        y += 2000
                    p.hire_date = datetime(y, m, d).date()
            except Exception:
                pass
        else:
            p.hire_date = None
        uid = request.form.get('user_id')
        p.user_id = int(uid) if uid and uid.isdigit() else None
        if not p.full_name:
            flash('Le nom complet est obligatoire.', 'danger')
            return render_template('personnel/form.html', item=p, users=User.query.filter_by(is_active=True).all())
        db.session.commit()
        flash('Fiche mise à jour.', 'success')
        return redirect(url_for('personnel.list_personnel'))
    return render_template('personnel/form.html', item=p, users=User.query.filter_by(is_active=True).all())


@personnel_bp.route('/<int:pid>/delete', methods=['POST'])
@login_required
def delete_personnel(pid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('personnel.list_personnel'))
    p = Personnel.query.get_or_404(pid)
    db.session.delete(p)
    db.session.commit()
    flash('Fiche supprimée.', 'success')
    return redirect(url_for('personnel.list_personnel'))
