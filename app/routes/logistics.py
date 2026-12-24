"""Module Logistique – véhicules, carnet de bord, inventaire."""
import os
import uuid
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from flask import (
    Blueprint, render_template, redirect, url_for, flash, request,
    current_app
)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from app import db
from app.models.logistics import (
    Vehicle, TripLog, InventoryItem, VehicleMaintenance, VehicleDocument,
    VehicleNote, DOC_TYPES,
)
from app.models.personnel import Personnel

logistics_bp = Blueprint('logistics', __name__)


def _can_access():
    return current_user.is_admin() or current_user.has_module('logistics') or current_user.has_module('projects')


def _can_manage():
    return current_user.is_admin() or current_user.has_module('logistics')


def _parse_date(s):
    if not s:
        return None
    try:
        parts = str(s).strip().split('/')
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


def _drivers():
    try:
        return Personnel.query.order_by(Personnel.full_name).all()
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return []


def _vehicle_performance(vehicle, date_from=None, date_to=None, include_fuel=True, include_maint=True, include_rep=True):
    q = TripLog.query.filter_by(vehicle_id=vehicle.id)
    if date_from:
        q = q.filter(TripLog.date >= date_from)
    if date_to:
        q = q.filter(TripLog.date <= date_to)
    trips = q.order_by(TripLog.date.asc()).all()
    total_km = 0
    total_fuel = Decimal('0')
    total_fuel_cost = Decimal('0')
    for t in trips:
        if t.km_driven:
            total_km += t.km_driven
        if t.fuel:
            total_fuel += Decimal(str(t.fuel))
        if getattr(t, 'fuel_cost_mga', None):
            total_fuel_cost += Decimal(str(t.fuel_cost_mga))

    mq = VehicleMaintenance.query.filter_by(vehicle_id=vehicle.id)
    if date_from:
        mq = mq.filter(VehicleMaintenance.date >= date_from)
    if date_to:
        mq = mq.filter(VehicleMaintenance.date <= date_to)
    maints = mq.all()
    cost_maint = sum((Decimal(str(m.cost or 0)) for m in maints if m.kind != 'reparation'), Decimal('0'))
    cost_rep = sum((Decimal(str(m.cost or 0)) for m in maints if m.kind == 'reparation'), Decimal('0'))

    total_cost = Decimal('0')
    if include_fuel:
        total_cost += total_fuel_cost
    if include_maint:
        total_cost += cost_maint
    if include_rep:
        total_cost += cost_rep

    avg_l100 = (float(total_fuel) * 100.0 / total_km) if total_km and total_fuel else None
    km_per_l = (total_km / float(total_fuel)) if total_fuel and total_km else None
    mga_per_km = (float(total_cost) / total_km) if total_km and total_cost else None

    return {
        'trips_count': len(trips),
        'total_km': total_km,
        'total_fuel': float(total_fuel) if total_fuel else 0,
        'total_fuel_cost': float(total_fuel_cost) if total_fuel_cost else 0,
        'cost_maint': float(cost_maint),
        'cost_rep': float(cost_rep),
        'total_cost': float(total_cost),
        'avg_l_100': round(avg_l100, 2) if avg_l100 else None,
        'km_per_l': round(km_per_l, 2) if km_per_l else None,
        'mga_per_km': round(mga_per_km, 2) if mga_per_km else None,
        'last_trip': trips[-1] if trips else None,
        'last_odometer': vehicle.odometer,
        'ops': trips,
        'maints': maints,
    }


# ─── Carnet de bord ──────────────────────────────────────
@logistics_bp.route('/carnet')
@login_required
def carnet():
    if not _can_access():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('main.dashboard'))
    trips = TripLog.query.order_by(TripLog.date.desc(), TripLog.id.desc()).limit(100).all()
    vehicles = Vehicle.query.order_by(Vehicle.name).all()
    return render_template('logistics/carnet.html', trips=trips, vehicles=vehicles, can_manage=_can_manage())


@logistics_bp.route('/carnet/new', methods=['GET', 'POST'])
@login_required
def carnet_new():
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.carnet'))
    vehicles = Vehicle.query.order_by(Vehicle.name).all()
    drivers = _drivers()
    preselect = request.args.get('vehicle_id', type=int)
    if request.method == 'POST':
        d = _parse_date(request.form.get('date')) or date.today()
        d_end = _parse_date(request.form.get('date_end'))
        vid = int(request.form['vehicle_id']) if request.form.get('vehicle_id') else None
        km_start = int(request.form['km_start']) if (request.form.get('km_start') or '').lstrip('-').isdigit() else None
        km_end = int(request.form['km_end']) if (request.form.get('km_end') or '').lstrip('-').isdigit() else None
        t = TripLog(
            date=d,
            date_end=d_end,
            vehicle_id=vid,
            driver=(request.form.get('driver') or '').strip() or None,
            destination=(request.form.get('destination') or '').strip() or None,
            purpose=(request.form.get('purpose') or '').strip() or None,
            km_start=km_start,
            km_end=km_end,
            fuel=_dec(request.form.get('fuel')) if request.form.get('fuel') else None,
            fuel_cost_mga=_dec(request.form.get('fuel_cost_mga')) if request.form.get('fuel_cost_mga') else None,
            notes=(request.form.get('notes') or '').strip() or None,
            created_by_id=current_user.id,
        )
        db.session.add(t)
        if vid and km_end is not None:
            v = Vehicle.query.get(vid)
            if v and (v.odometer is None or km_end > (v.odometer or 0)):
                v.odometer = km_end
        db.session.commit()
        flash('Mouvement enregistré.', 'success')
        if request.form.get('return_vehicle') and vid:
            return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='mouvements'))
        return redirect(url_for('logistics.carnet'))
    # préremplir km départ avec odemètre véhicule
    pre_km = None
    if preselect:
        vv = Vehicle.query.get(preselect)
        if vv:
            pre_km = vv.odometer
    return render_template(
        'logistics/carnet_form.html', trip=None, vehicles=vehicles, drivers=drivers,
        preselect=preselect, pre_km=pre_km, today=date.today().strftime('%d/%m/%y'),
    )


# ─── Véhicules ───────────────────────────────────────────
@logistics_bp.route('/vehicles', methods=['GET', 'POST'])
@login_required
def vehicles():
    if not _can_access():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('main.dashboard'))
    if request.method == 'POST':
        if not _can_manage():
            flash('Accès non autorisé.', 'warning')
            return redirect(url_for('logistics.vehicles'))
        # Surnom = name
        name = (request.form.get('name') or request.form.get('surnom') or '').strip()
        if not name:
            flash('Le surnom est obligatoire.', 'danger')
            return redirect(url_for('logistics.vehicles'))
        year = request.form.get('year')
        odo = request.form.get('odometer')
        v = Vehicle(
            name=name,
            plate=(request.form.get('plate') or '').strip() or None,
            type=(request.form.get('type') or '').strip() or None,
            brand=(request.form.get('brand') or '').strip() or None,
            model=(request.form.get('model') or '').strip() or None,
            year=int(year) if (year or '').isdigit() else None,
            fuel_type=(request.form.get('fuel_type') or '').strip() or None,
            odometer=int(odo) if (odo or '').isdigit() else None,
            status=request.form.get('status') or 'disponible',
            notes=(request.form.get('notes') or '').strip() or None,
        )
        db.session.add(v)
        db.session.flush()
        # Documents à la création
        upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'vehicles')
        os.makedirs(upload_dir, exist_ok=True)
        for key, label, _has_exp in DOC_TYPES:
            f = request.files.get(f'file_{key}')
            exp = _parse_date(request.form.get(f'exp_{key}'))
            if (f and f.filename) or exp or request.form.get(f'note_{key}'):
                filename = original = None
                if f and f.filename:
                    original = secure_filename(f.filename)
                    ext = os.path.splitext(original)[1]
                    filename = f'{uuid.uuid4().hex}{ext}'
                    f.save(os.path.join(upload_dir, filename))
                db.session.add(VehicleDocument(
                    vehicle_id=v.id,
                    title=label,
                    doc_type=key,
                    filename=filename,
                    original_name=original,
                    expiry_date=exp,
                    notes=(request.form.get(f'note_{key}') or '').strip() or None,
                    created_by_id=current_user.id,
                ))
        db.session.commit()
        flash('Véhicule ajouté.', 'success')
        return redirect(url_for('logistics.vehicle_detail', vid=v.id))
    items = Vehicle.query.order_by(Vehicle.name).all()
    return render_template(
        'logistics/vehicles.html', items=items, can_manage=_can_manage(), doc_types=DOC_TYPES,
    )


@logistics_bp.route('/vehicles/<int:vid>')
@login_required
def vehicle_detail(vid):
    if not _can_access():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('main.dashboard'))
    v = Vehicle.query.get_or_404(vid)
    tab = request.args.get('tab') or 'mouvements'
    trips = TripLog.query.filter_by(vehicle_id=v.id).order_by(TripLog.date.desc(), TripLog.id.desc()).all()
    maints = VehicleMaintenance.query.filter_by(vehicle_id=v.id, kind='maintenance').order_by(VehicleMaintenance.date.desc()).all()
    reps = VehicleMaintenance.query.filter_by(vehicle_id=v.id, kind='reparation').order_by(VehicleMaintenance.date.desc()).all()
    docs = VehicleDocument.query.filter_by(vehicle_id=v.id).order_by(VehicleDocument.created_at.desc()).all()
    notes = VehicleNote.query.filter_by(vehicle_id=v.id).order_by(VehicleNote.created_at.desc()).all()

    d_from = _parse_date(request.args.get('from'))
    d_to = _parse_date(request.args.get('to'))
    inc_fuel = request.args.get('p_fuel', '1') != '0'
    inc_maint = request.args.get('p_maint', '1') != '0'
    inc_rep = request.args.get('p_rep', '1') != '0'
    perf = _vehicle_performance(v, d_from, d_to, inc_fuel, inc_maint, inc_rep)

    total_maint = sum((float(m.cost or 0) for m in maints), 0.0)
    total_rep = sum((float(m.cost or 0) for m in reps), 0.0)

    return render_template(
        'logistics/vehicle_detail.html',
        v=v, tab=tab, trips=trips, maints=maints, reps=reps, docs=docs, notes=notes,
        perf=perf, total_maint=total_maint, total_rep=total_rep,
        can_manage=_can_manage(), drivers=_drivers(),
        today=date.today().strftime('%d/%m/%y'),
        d_from=request.args.get('from') or '',
        d_to=request.args.get('to') or '',
        inc_fuel=inc_fuel, inc_maint=inc_maint, inc_rep=inc_rep,
        doc_types=DOC_TYPES,
    )


@logistics_bp.route('/vehicles/<int:vid>/edit', methods=['GET', 'POST'])
@login_required
def vehicle_edit(vid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.vehicle_detail', vid=vid))
    v = Vehicle.query.get_or_404(vid)
    if request.method == 'POST':
        name = (request.form.get('name') or '').strip()
        if not name:
            flash('Le surnom est obligatoire.', 'danger')
            return render_template('logistics/vehicle_form.html', v=v)
        v.name = name
        v.plate = (request.form.get('plate') or '').strip() or None
        v.type = (request.form.get('type') or '').strip() or None
        v.brand = (request.form.get('brand') or '').strip() or None
        v.model = (request.form.get('model') or '').strip() or None
        year = request.form.get('year')
        v.year = int(year) if (year or '').isdigit() else None
        v.fuel_type = (request.form.get('fuel_type') or '').strip() or None
        odo = request.form.get('odometer')
        v.odometer = int(odo) if (odo or '').isdigit() else None
        v.status = request.form.get('status') or 'disponible'
        v.notes = (request.form.get('notes') or '').strip() or None
        db.session.commit()
        flash('Véhicule mis à jour.', 'success')
        return redirect(url_for('logistics.vehicle_detail', vid=v.id))
    return render_template('logistics/vehicle_form.html', v=v)


@logistics_bp.route('/vehicles/<int:vid>/delete', methods=['POST'])
@login_required
def vehicle_delete(vid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.vehicles'))
    v = Vehicle.query.get_or_404(vid)
    db.session.delete(v)
    db.session.commit()
    flash('Véhicule supprimé.', 'success')
    return redirect(url_for('logistics.vehicles'))


@logistics_bp.route('/vehicles/<int:vid>/trip', methods=['POST'])
@login_required
def vehicle_trip_add(vid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='mouvements'))
    v = Vehicle.query.get_or_404(vid)
    d = _parse_date(request.form.get('date')) or date.today()
    d_end = _parse_date(request.form.get('date_end'))
    km_start = int(request.form['km_start']) if (request.form.get('km_start') or '').lstrip('-').isdigit() else (v.odometer)
    km_end = int(request.form['km_end']) if (request.form.get('km_end') or '').lstrip('-').isdigit() else None
    t = TripLog(
        vehicle_id=v.id,
        date=d,
        date_end=d_end,
        driver=(request.form.get('driver') or '').strip() or None,
        destination=(request.form.get('destination') or '').strip() or None,
        purpose=(request.form.get('purpose') or '').strip() or None,
        km_start=km_start,
        km_end=km_end,
        fuel=_dec(request.form.get('fuel')) if request.form.get('fuel') else None,
        fuel_cost_mga=_dec(request.form.get('fuel_cost_mga')) if request.form.get('fuel_cost_mga') else None,
        notes=(request.form.get('notes') or '').strip() or None,
        created_by_id=current_user.id,
    )
    db.session.add(t)
    if km_end is not None and (v.odometer is None or km_end > (v.odometer or 0)):
        v.odometer = km_end
    db.session.commit()
    flash('Mouvement enregistré.', 'success')
    return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='mouvements'))


@logistics_bp.route('/vehicles/<int:vid>/maintenance', methods=['POST'])
@login_required
def vehicle_maintenance_add(vid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.vehicle_detail', vid=vid))
    v = Vehicle.query.get_or_404(vid)
    d = _parse_date(request.form.get('date')) or date.today()
    kind = request.form.get('kind') or 'maintenance'
    title = (request.form.get('title') or request.form.get('description') or '').strip()
    if not title:
        flash('Description obligatoire.', 'danger')
        return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='reparations' if kind == 'reparation' else 'maintenance'))
    odo = request.form.get('odometer')
    m = VehicleMaintenance(
        vehicle_id=v.id,
        date=d,
        kind=kind,
        title=title[:200],
        description=(request.form.get('description') or '').strip() or None,
        cost=_dec(request.form.get('cost')) if request.form.get('cost') else None,
        currency=request.form.get('currency') or 'MGA',
        odometer=int(odo) if (odo or '').isdigit() else (v.odometer),
        garage=(request.form.get('garage') or '').strip() or None,
        created_by_id=current_user.id,
    )
    db.session.add(m)
    if request.form.get('set_status') == '1':
        v.status = 'maintenance'
    db.session.commit()
    flash('Intervention enregistrée.', 'success')
    tab = 'reparations' if kind == 'reparation' else 'maintenance'
    return redirect(url_for('logistics.vehicle_detail', vid=vid, tab=tab))


@logistics_bp.route('/vehicles/<int:vid>/documents', methods=['POST'])
@login_required
def vehicle_document_add(vid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='documents'))
    v = Vehicle.query.get_or_404(vid)
    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Titre obligatoire.', 'danger')
        return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='documents'))
    filename = original = None
    f = request.files.get('file')
    if f and f.filename:
        upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'vehicles')
        os.makedirs(upload_dir, exist_ok=True)
        original = secure_filename(f.filename)
        ext = os.path.splitext(original)[1]
        filename = f'{uuid.uuid4().hex}{ext}'
        f.save(os.path.join(upload_dir, filename))
    doc = VehicleDocument(
        vehicle_id=v.id,
        title=title,
        doc_type=(request.form.get('doc_type') or '').strip() or None,
        filename=filename,
        original_name=original,
        expiry_date=_parse_date(request.form.get('expiry_date')),
        notes=(request.form.get('notes') or '').strip() or None,
        created_by_id=current_user.id,
    )
    db.session.add(doc)
    db.session.commit()
    flash('Document ajouté.', 'success')
    return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='documents'))


@logistics_bp.route('/vehicles/<int:vid>/notes', methods=['POST'])
@login_required
def vehicle_note_add(vid):
    if not _can_manage():
        flash('Accès non autorisé.', 'warning')
        return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='performance'))
    v = Vehicle.query.get_or_404(vid)
    body = (request.form.get('body') or '').strip()
    if not body:
        flash('Note vide.', 'danger')
        return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='performance'))
    odo = request.form.get('odometer')
    n = VehicleNote(
        vehicle_id=v.id,
        date=_parse_date(request.form.get('date')) or date.today(),
        odometer=int(odo) if (odo or '').isdigit() else v.odometer,
        body=body,
        created_by_id=current_user.id,
    )
    db.session.add(n)
    db.session.commit()
    flash('Note enregistrée.', 'success')
    return redirect(url_for('logistics.vehicle_detail', vid=vid, tab='performance'))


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
        status = 'rupture' if qty <= 0 else ('bas' if min_q and qty <= min_q else 'ok')
        item = InventoryItem(
            name=name,
            code=(request.form.get('code') or '').strip() or None,
            category=(request.form.get('category') or '').strip() or None,
            unit=(request.form.get('unit') or 'u').strip() or 'u',
            quantity=qty, min_quantity=min_q,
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
        item.status = 'rupture' if item.quantity <= 0 else ('bas' if item.min_quantity and item.quantity <= item.min_quantity else 'ok')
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
