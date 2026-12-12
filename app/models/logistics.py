from datetime import datetime
from app import db


class Vehicle(db.Model):
    """Véhicule du parc."""
    __tablename__ = 'vehicles'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    plate = db.Column(db.String(40), nullable=True)
    type = db.Column(db.String(60), nullable=True)  # voiture, camion, moto…
    status = db.Column(db.String(20), default='disponible')  # disponible | en_mission | maintenance
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    trips = db.relationship('TripLog', backref='vehicle', cascade='all, delete-orphan')


class TripLog(db.Model):
    """Entrée du carnet de bord."""
    __tablename__ = 'trip_logs'
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), nullable=True)
    date = db.Column(db.Date, nullable=False)
    driver = db.Column(db.String(120), nullable=True)
    destination = db.Column(db.String(200), nullable=True)
    purpose = db.Column(db.String(300), nullable=True)
    km_start = db.Column(db.Integer, nullable=True)
    km_end = db.Column(db.Integer, nullable=True)
    fuel = db.Column(db.Numeric(12, 2), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.relationship('User', foreign_keys=[created_by_id])


class InventoryItem(db.Model):
    """Article d'inventaire / stock."""
    __tablename__ = 'inventory_items'
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), nullable=True)
    name = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(100), nullable=True)
    unit = db.Column(db.String(30), default='u')
    quantity = db.Column(db.Numeric(14, 2), default=0)
    min_quantity = db.Column(db.Numeric(14, 2), default=0)
    location = db.Column(db.String(120), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), default='ok')  # ok | bas | rupture
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
