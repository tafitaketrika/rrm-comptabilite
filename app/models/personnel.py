from datetime import datetime, date
from app import db


class Personnel(db.Model):
    """Fiche personnel (RH) – distincte du compte utilisateur applicatif."""
    __tablename__ = 'personnel'

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(150), nullable=False)
    nickname = db.Column(db.String(80), nullable=True)
    matricule = db.Column(db.String(40), unique=True, nullable=True)
    position = db.Column(db.String(120), nullable=True)  # Poste / fonction
    department = db.Column(db.String(120), nullable=True)
    phone = db.Column(db.String(40), nullable=True)
    email = db.Column(db.String(120), nullable=True)
    hire_date = db.Column(db.Date, nullable=True)
    status = db.Column(db.String(20), default='actif')  # actif | inactif | conge
    notes = db.Column(db.Text, nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)  # lien optionnel compte
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship('User', foreign_keys=[user_id])

    def display_name(self):
        return self.nickname or self.full_name
