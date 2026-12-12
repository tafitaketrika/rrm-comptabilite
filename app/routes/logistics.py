from datetime import datetime
from decimal import Decimal, InvalidOperation
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app import db
from app.models.logistics import Vehicle, TripLog, InventoryItem

logistics_bp = Blueprint('logistics', __name__)


def _can_access():
    return current_user.is_admin() or current_user.has_module('logistics') or current_user.has_module('projects')


def _can_manage():
    return current_user.is_admin() or current_user.has_module('logistics')


def _parse_date(s):
    s = (s or '').strip().replace('-', '/')
    if not s:
        return None
    try:
        parts = s.split('/')
        if len(parts) == 3:
            d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
            if y < 100:
                y += 2000
            return datetime(y, m, d).date()
    except Exception:
        return None
    return None


def _dec(s, default=0):
    try:
        return Decimal(str(s).replace(',', '.').strip() or default)
    except (InvalidOperation, ValueError):
        return Decimal(default)


# ─── Carnet de bord ──────────────────────────────────────
@logistics_bp.route('/carnet')
@login_required
def carnet():
    if not _can_access():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('main.dashboard'))
    trips = TripLog.query.order_by(TripLog.date.desc(), TripLog.id.desc()).limit(100).all()
    vehicles = Vehicle.query.order_by(Vehicle.name).all()
    return render_template('logistics/carnet.html', trips=trips, vehicles=vehicles)


@logistics_bp.route('/carnet/new', methods=['GET', 'POST'])
@login_required
def carnet_new():
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.carnet'))
    vehicles = Vehicle.query.order_by(Vehicle.name).all()
    if request.method == 'POST':
        d = _parse_date(request.form.get('date'))
        if not d:
            flash('Date obligatoire (jj/mm/aa).', 'danger')
            return render_template('logistics/carnet_form.html', trip=None, vehicles=vehicles)
        t = TripLog(
            date=d,
            vehicle_id=int(request.form['vehicle_id']) if request.form.get('vehicle_id') else None,
            driver=(request.form.get('driver') or '').strip() or None,
            destination=(request.form.get('destination') or '').strip() or None,
            purpose=(request.form.get('purpose') or '').strip() or None,
            km_start=int(request.form['km_start']) if (request.form.get('km_start') or '').isdigit() else None,
            km_end=int(request.form['km_end']) if (request.form.get('km_end') or '').isdigit() else None,
            fuel=_dec(request.form.get('fuel')) if request.form.get('fuel') else None,
            notes=(request.form.get('notes') or '').strip() or None,
            created_by_id=current_user.id,
        )
        db.session.add(t)
        db.session.commit()
        flash('Entrée ajoutée au carnet.', 'success')
        return redirect(url_for('logistics.carnet'))
    return render_template('logistics/carnet_form.html', trip=None, vehicles=vehicles)


@logistics_bp.route('/vehicles', methods=['GET', 'POST'])
@login_required
def vehicles():
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.carnet'))
    if request.method == 'POST':
        name = (request.form.get('name') or '').strip()
        if name:
            v = Vehicle(
                name=name,
                plate=(request.form.get('plate') or '').strip() or None,
                type=(request.form.get('type') or '').strip() or None,
                status=request.form.get('status') or 'disponible',
            )
            db.session.add(v)
            db.session.commit()
            flash('Véhicule ajouté.', 'success')
        return redirect(url_for('logistics.vehicles'))
    items = Vehicle.query.order_by(Vehicle.name).all()
    return render_template('logistics/vehicles.html', items=items)


# ─── Inventaire ──────────────────────────────────────────
@logistics_bp.route('/inventaire')
@login_required
def inventaire():
    if not _can_access():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('main.dashboard'))
    q = (request.args.get('q') or '').strip()
    query = InventoryItem.query
    if q:
        like = f'%{q}%'
        query = query.filter(db.or_(
            InventoryItem.name.ilike(like),
            InventoryItem.code.ilike(like),
            InventoryItem.category.ilike(like),
        ))
    items = query.order_by(InventoryItem.name).all()
    return render_template('logistics/inventaire.html', items=items, q=q)


@logistics_bp.route('/inventaire/new', methods=['GET', 'POST'])
@login_required
def inventaire_new():
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.inventaire'))
    if request.method == 'POST':
        name = (request.form.get('name') or '').strip()
        if not name:
            flash('Le nom est obligatoire.', 'danger')
            return render_template('logistics/inventaire_form.html', item=None)
        qty = _dec(request.form.get('quantity'))
        min_q = _dec(request.form.get('min_quantity'))
        status = 'ok'
        if qty <= 0:
            status = 'rupture'
        elif min_q and qty <= min_q:
            status = 'bas'
        item = InventoryItem(
            code=(request.form.get('code') or '').strip() or None,
            name=name,
            category=(request.form.get('category') or '').strip() or None,
            unit=(request.form.get('unit') or 'u').strip() or 'u',
            quantity=qty,
            min_quantity=min_q,
            location=(request.form.get('location') or '').strip() or None,
            notes=(request.form.get('notes') or '').strip() or None,
            status=status,
        )
        db.session.add(item)
        db.session.commit()
        flash('Article ajouté.', 'success')
        return redirect(url_for('logistics.inventaire'))
    return render_template('logistics/inventaire_form.html', item=None)


@logistics_bp.route('/inventaire/<int:iid>/edit', methods=['GET', 'POST'])
@login_required
def inventaire_edit(iid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.inventaire'))
    item = InventoryItem.query.get_or_404(iid)
    if request.method == 'POST':
        item.name = (request.form.get('name') or '').strip()
        item.code = (request.form.get('code') or '').strip() or None
        item.category = (request.form.get('category') or '').strip() or None
        item.unit = (request.form.get('unit') or 'u').strip() or 'u'
        item.quantity = _dec(request.form.get('quantity'))
        item.min_quantity = _dec(request.form.get('min_quantity'))
        item.location = (request.form.get('location') or '').strip() or None
        item.notes = (request.form.get('notes') or '').strip() or None
        if item.quantity <= 0:
            item.status = 'rupture'
        elif item.min_quantity and item.quantity <= item.min_quantity:
            item.status = 'bas'
        else:
            item.status = 'ok'
        if not item.name:
            flash('Le nom est obligatoire.', 'danger')
            return render_template('logistics/inventaire_form.html', item=item)
        db.session.commit()
        flash('Article mis à jour.', 'success')
        return redirect(url_for('logistics.inventaire'))
    return render_template('logistics/inventaire_form.html', item=item)


@logistics_bp.route('/inventaire/<int:iid>/delete', methods=['POST'])
@login_required
def inventaire_delete(iid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.inventaire'))
    item = InventoryItem.query.get_or_404(iid)
    db.session.delete(item)
    db.session.commit()
    flash('Article supprimé.', 'success')
    return redirect(url_for('logistics.inventaire'))
