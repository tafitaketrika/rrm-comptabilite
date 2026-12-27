import os
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from dotenv import load_dotenv

load_dotenv()

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = 'auth.login'
login_manager.login_message_category = 'info'


def create_app():
    app = Flask(__name__)
    
    # Configuration
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'rrm-antsirabe-secret-key-2026-change-in-prod')
    
    # Base de données : PostgreSQL sur Render, SQLite en local
    database_url = os.environ.get('DATABASE_URL')
    if database_url:
        # Render: postgres:// → postgresql+psycopg2:// (driver explicite)
        if database_url.startswith('postgres://'):
            database_url = database_url.replace('postgres://', 'postgresql+psycopg2://', 1)
        elif database_url.startswith('postgresql://'):
            database_url = database_url.replace('postgresql://', 'postgresql+psycopg2://', 1)
        app.config['SQLALCHEMY_DATABASE_URI'] = database_url
    else:
        app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:////tmp/rrm_finance.db'
    
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['UPLOAD_FOLDER'] = os.path.join(os.path.abspath(os.path.dirname(__file__)), 'static', 'uploads')
    app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16 MB max
    app.config['ALLOWED_EXTENSIONS'] = {'png', 'jpg', 'jpeg', 'gif', 'pdf', 'webp'}

    # Créer le dossier uploads s'il n'existe pas
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)

    from app.models.user import User, UserModulePermission, UserAccountPermission
    from app.models.account import Account
    from app.models.operator import Operator
    from app.models.period import Period
    from app.models.entry import JournalEntry, JournalLine, Attachment
    from app.models.budget import Budget, BudgetLine
    from app.models.cost_center import CostCenter
    from app.models.personnel import Personnel
    from app.models.logistics import Vehicle, TripLog, InventoryItem, VehicleMaintenance, VehicleDocument, VehicleNote


    def _ensure_logistics_schema():
        """Ajoute colonnes / tables Lot E si absentes (Postgres/SQLite)."""
        try:
            from sqlalchemy import text, inspect
            insp = inspect(db.engine)
            tables = set(insp.get_table_names())
            # Nouvelles tables
            db.create_all()
            if 'vehicles' in tables or 'vehicles' in set(inspect(db.engine).get_table_names()):
                cols = {c['name'] for c in inspect(db.engine).get_columns('vehicles')}
                for name, typ in [
                    ('brand', 'VARCHAR(80)'),
                    ('model', 'VARCHAR(80)'),
                    ('year', 'INTEGER'),
                    ('fuel_type', 'VARCHAR(40)'),
                    ('odometer', 'INTEGER'),
                ]:
                    if name not in cols:
                        try:
                            with db.engine.begin() as conn:
                                conn.execute(text('ALTER TABLE vehicles ADD COLUMN %s %s' % (name, typ)))
                        except Exception:
                            pass
            tables = set(inspect(db.engine).get_table_names())
            if 'trip_logs' in tables:
                cols = {c['name'] for c in inspect(db.engine).get_columns('trip_logs')}
                for name, typ in [
                    ('date_end', 'DATE'),
                    ('fuel_cost_mga', 'NUMERIC(14,2)'),
                ]:
                    if name not in cols:
                        try:
                            with db.engine.begin() as conn:
                                conn.execute(text('ALTER TABLE trip_logs ADD COLUMN %s %s' % (name, typ)))
                        except Exception:
                            pass
        except Exception as e:
            try:
                current_app = None
            except Exception:
                pass


    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    @login_manager.unauthorized_handler
    def unauthorized():
        from flask import request, jsonify, redirect, url_for
        # Appels AJAX / API → JSON 401 (évite d'alerter le HTML de login)
        xhr = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        wants_json = 'application/json' in (request.headers.get('Accept') or '')
        if xhr or wants_json or request.path.startswith('/projects/cards') or '/cards' in request.path or request.method in ('POST', 'PUT', 'DELETE', 'PATCH'):
            return jsonify({'ok': False, 'error': 'Session expirée. Rechargez la page et reconnectez-vous.', 'auth': False}), 401
        return redirect(url_for('auth.login'))

    # Blueprints
    from app.routes.auth import auth_bp
    from app.routes.main import main_bp
    from app.routes.users import users_bp
    from app.routes.accounts import accounts_bp
    from app.routes.journal import journal_bp
    from app.routes.reports import reports_bp
    from app.routes.budgets import budgets_bp
    from app.routes.projects import projects_bp
    from app.routes.personnel import personnel_bp
    from app.routes.logistics import logistics_bp
    from app.routes.archives import archives_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(users_bp, url_prefix='/users')
    app.register_blueprint(accounts_bp, url_prefix='/accounts')
    app.register_blueprint(journal_bp, url_prefix='/journal')
    app.register_blueprint(reports_bp, url_prefix='/reports')
    app.register_blueprint(budgets_bp, url_prefix='/budgets')
    app.register_blueprint(projects_bp, url_prefix='/projects')
    app.register_blueprint(personnel_bp, url_prefix='/personnel')
    app.register_blueprint(logistics_bp, url_prefix='/logistics')
    app.register_blueprint(archives_bp, url_prefix='/archives')

    def _code_body(code):
        """Corps du code sans préfixe année : 01.02.03.04.001 (5 niveaux)."""
        if not code:
            return ''
        s = str(code).replace(' ', '').replace('-', '').replace('.', '')
        # préfixe année collé (26 + corps 8–11)
        if len(s) >= 4 and s[:2].isdigit():
            yy = int(s[:2])
            if 20 <= yy <= 40 and len(s) in (10, 11, 12, 13):
                s = s[2:]
        # paddings historiques 4 niveaux
        if len(s) == 8 and not s.startswith('0'):
            s = '0' + s
        elif len(s) % 2 == 1 and len(s) < 7:
            s = '0' + s
        # 5 niveaux : 2+2+2+2+3 = 11
        if len(s) == 11:
            return f'{s[0:2]}.{s[2:4]}.{s[4:6]}.{s[6:8]}.{s[8:11]}'
        if len(s) == 9:
            # ancien format 4 niveaux 2+2+2+3
            return f'{s[0:2]}.{s[2:4]}.{s[4:6]}.{s[6:9]}'
        if len(s) == 8:
            return f'{s[0:2]}.{s[2:4]}.{s[4:6]}.{s[6:8]}'
        if len(s) == 7:
            s = '0' + s
            return f'{s[0:2]}.{s[2:4]}.{s[4:6]}.{s[6:8]}'
        if len(s) == 6:
            return f'{s[0:2]}.{s[2:4]}.{s[4:6]}'
        if len(s) == 4:
            return f'{s[0:2]}.{s[2:4]}'
        if len(s) == 2:
            return s
        # générique
        if len(s) > 8 and len(s) != 11:
            head, tail = s[:-3], s[-3:]
            parts = [head[i:i+2] for i in range(0, len(head), 2)]
            return '.'.join(parts + [tail])
        parts = [s[i:i+2] for i in range(0, len(s), 2)]
        return '.'.join(parts)

    @app.template_filter('format_code')
    def format_account_code(code, year=None):
        """Affichage écran : code SANS préfixe année (01.02.01.001).
        Passer year=26 pour export / détail avec préfixe."""
        body = _code_body(code)
        if not body:
            return ''
        if year is None or year == '':
            return body
        try:
            yy = int(year) % 100
            return f'{yy:02d}.{body}'
        except (TypeError, ValueError):
            return body

    @app.template_filter('format_code_year')
    def format_account_code_year(code, year=None):
        """Code AVEC préfixe année (détail écriture, export CSV)."""
        from datetime import date as _d
        if year is None or year == '':
            year = _d.today().year % 100
        return format_account_code(code, year)

    @app.template_filter('format_code_acc')
    def format_account_code_acc(account):
        """Affichage plan comptable : SANS préfixe année."""
        if account is None:
            return ''
        code = getattr(account, 'code', account)
        return format_account_code(code, None)

    with app.app_context():
        from app.models import project as _project_models  # noqa: F401
        db.create_all()
        _ensure_logistics_schema()
        try:
            from sqlalchemy import text, inspect
            insp = inspect(db.engine)
            if 'budgets' in insp.get_table_names():
                cols = [c['name'] for c in insp.get_columns('budgets')]
                with db.engine.begin() as conn:
                    if 'currency' not in cols:
                        conn.execute(text("ALTER TABLE budgets ADD COLUMN currency VARCHAR(3) DEFAULT 'MGA'"))
                    if 'assigned_to_json' not in cols:
                        conn.execute(text("ALTER TABLE budgets ADD COLUMN assigned_to_json TEXT"))
                    if 'cc_to_json' not in cols:
                        conn.execute(text("ALTER TABLE budgets ADD COLUMN cc_to_json TEXT"))
            if 'cards' in insp.get_table_names():
                ccols = [c['name'] for c in insp.get_columns('cards')]
                if 'completed_date' not in ccols:
                    with db.engine.begin() as conn:
                        conn.execute(text("ALTER TABLE cards ADD COLUMN completed_date DATE"))
                if 'cover_attachment_id' not in ccols:
                    with db.engine.begin() as conn:
                        conn.execute(text("ALTER TABLE cards ADD COLUMN cover_attachment_id INTEGER"))
                for col in ('start_time', 'due_time', 'completed_time'):
                    if col not in ccols:
                        with db.engine.begin() as conn:
                            conn.execute(text(f"ALTER TABLE cards ADD COLUMN {col} VARCHAR(5)"))
            if 'card_budget_lines' in insp.get_table_names():
                bcols = [c['name'] for c in insp.get_columns('card_budget_lines')]
                if 'kind' not in bcols:
                    with db.engine.begin() as conn:
                        conn.execute(text("ALTER TABLE card_budget_lines ADD COLUMN kind VARCHAR(20) DEFAULT 'specifique'"))
            if 'card_checklist_items' in insp.get_table_names():
                icols = [c['name'] for c in insp.get_columns('card_checklist_items')]
                with db.engine.begin() as conn:
                    if 'time_str' not in icols:
                        conn.execute(text("ALTER TABLE card_checklist_items ADD COLUMN time_str VARCHAR(10)"))
                    if 'participants' not in icols:
                        conn.execute(text("ALTER TABLE card_checklist_items ADD COLUMN participants VARCHAR(300)"))
                    if 'prerequisites' not in icols:
                        conn.execute(text("ALTER TABLE card_checklist_items ADD COLUMN prerequisites VARCHAR(300)"))
            # Colonne nickname
            if 'users' in insp.get_table_names():
                ucols = [c['name'] for c in insp.get_columns('users')]
                if 'nickname' not in ucols:
                    with db.engine.begin() as conn:
                        conn.execute(text("ALTER TABLE users ADD COLUMN nickname VARCHAR(80)"))
            if 'notifications' not in insp.get_table_names():
                with db.engine.begin() as conn:
                    conn.execute(text("""
                        CREATE TABLE IF NOT EXISTS notifications (
                            id SERIAL PRIMARY KEY,
                            user_id INTEGER NOT NULL,
                            card_id INTEGER,
                            message VARCHAR(300) NOT NULL,
                            is_read BOOLEAN DEFAULT FALSE,
                            created_at TIMESTAMP
                        )
                    """))
        except Exception as _e:
            print('budget cols migrate:', _e)
        from app.utils.init_data import init_default_data
        init_default_data()

    # Service Worker à la racine (scope / pour PWA)
    @app.route('/sw.js')
    def service_worker():
        from flask import send_from_directory, current_app, make_response
        resp = make_response(send_from_directory(current_app.static_folder, 'sw.js'))
        resp.headers['Content-Type'] = 'application/javascript; charset=utf-8'
        resp.headers['Service-Worker-Allowed'] = '/'
        resp.headers['Cache-Control'] = 'no-cache'
        return resp

    @app.errorhandler(500)
    def handle_500(e):
        from flask import request, jsonify
        msg = str(getattr(e, 'original_exception', e) or e)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({'ok': False, 'error': msg[:400]}), 500
        # Message visible pour diagnostic (à retirer en prod si besoin)
        return f"<h3>Erreur 500</h3><pre style='white-space:pre-wrap'>{msg[:800]}</pre>", 500

    return app
