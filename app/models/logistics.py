from datetime import datetime
from app import db


class Vehicle(db.Model):
    """Véhicule du parc."""
    __tablename__ = 'vehicles'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)  # Surnom (ex. LAND ROVER)
    plate = db.Column(db.String(40), nullable=True)   # Plaque
    type = db.Column(db.String(60), nullable=True)
    brand = db.Column(db.String(80), nullable=True)   # Marque
    model = db.Column(db.String(80), nullable=True)   # Modèle
    year = db.Column(db.Integer, nullable=True)
    fuel_type = db.Column(db.String(40), nullable=True)
    odometer = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(20), default='disponible')
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    trips = db.relationship('TripLog', backref='vehicle', cascade='all, delete-orphan', lazy='dynamic')
    maintenances = db.relationship('VehicleMaintenance', backref='vehicle', cascade='all, delete-orphan', lazy='dynamic')
    documents = db.relationship('VehicleDocument', backref='vehicle', cascade='all, delete-orphan', lazy='dynamic')
    vehicle_notes = db.relationship('VehicleNote', backref='vehicle', cascade='all, delete-orphan', lazy='dynamic')

    def status_label(self):
        return {
            'disponible': 'Disponible',
            'en_mission': 'En mission',
            'maintenance': 'Maintenance',
            'hors_service': 'Hors service',
        }.get(self.status or '', self.status or '—')

    def display_title(self):
        """Affichage type croquis : SURNOM (sans double préfixe TYPE:)."""
        name = (self.name or '').strip()
        if not name:
            return '—'
        # Si le nom contient déjà un préfixe type (MOTO:, 4x4:, …) on n'ajoute rien
        if ':' in name:
            return name
        typ = (self.type or '').strip().upper()
        if typ in ('MOTO', 'MOTOS'):
            return f"{typ}:{name}"
        return name



class TripLog(db.Model):
    """Mouvement / carnet de bord."""
    __tablename__ = 'trip_logs'
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), nullable=True)
    date = db.Column(db.Date, nullable=False)           # date départ
    date_end = db.Column(db.Date, nullable=True)        # date arrivée
    driver = db.Column(db.String(120), nullable=True)
    destination = db.Column(db.String(200), nullable=True)
    purpose = db.Column(db.String(300), nullable=True)
    km_start = db.Column(db.Integer, nullable=True)
    km_end = db.Column(db.Integer, nullable=True)
    fuel = db.Column(db.Numeric(12, 2), nullable=True)          # litres
    fuel_cost_mga = db.Column(db.Numeric(14, 2), nullable=True) # coût carburant MGA
    notes = db.Column(db.Text, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.relationship('User', foreign_keys=[created_by_id])

    @property
    def km_driven(self):
        if self.km_start is not None and self.km_end is not None and self.km_end >= self.km_start:
            return self.km_end - self.km_start
        return None


class VehicleMaintenance(db.Model):
    """Maintenance ou réparation."""
    __tablename__ = 'vehicle_maintenances'
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), nullable=False)
    date = db.Column(db.Date, nullable=False)
    kind = db.Column(db.String(30), default='maintenance')  # maintenance | reparation
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=True)
    cost = db.Column(db.Numeric(14, 2), nullable=True)
    currency = db.Column(db.String(3), default='MGA')
    odometer = db.Column(db.Integer, nullable=True)
    garage = db.Column(db.String(120), nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class VehicleDocument(db.Model):
    """Document véhicule (carte grise, assurance…)."""
    __tablename__ = 'vehicle_documents'
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    doc_type = db.Column(db.String(60), nullable=True)
    filename = db.Column(db.String(255), nullable=True)
    original_name = db.Column(db.String(255), nullable=True)
    expiry_date = db.Column(db.Date, nullable=True)
    notes = db.Column(db.Text, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class VehicleNote(db.Model):
    """Note libre sur un véhicule."""
    __tablename__ = 'vehicle_notes'
    id = db.Column(db.Integer, primary_key=True)
    vehicle_id = db.Column(db.Integer, db.ForeignKey('vehicles.id'), nullable=False)
    date = db.Column(db.Date, nullable=True)
    odometer = db.Column(db.Integer, nullable=True)
    body = db.Column(db.Text, nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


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
    status = db.Column(db.String(20), default='ok')
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


DOC_TYPES = [
    ('carte_grise', 'Carte grise', True),
    ('assurance', 'Assurance', True),
    ('attestation_visite', 'Attestation / autorisation de mise en circulation', True),
    ('pv_visite', 'Procès-verbal de visite technique', True),
    ('carnet_entretien', "Carnet d'entretien du véhicule", False),
    ('non_affectation', 'Attestation de non affectation au transport à titre onéreux', False),
    ('autre', 'Autre', False),
]
