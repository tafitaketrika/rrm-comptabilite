from datetime import date

from flask import Blueprint, render_template, redirect, url_for, flash, request, abort, Response, current_app
from flask_login import login_required, current_user
from app.models.account import Account
from app import db
import csv
import io

accounts_bp = Blueprint('accounts', __name__)

def _accounts_json():
    """Liste des comptes avec ancêtres pour le formulaire."""
    accounts = Account.query.order_by(Account.code).all()
    # Précharger parents
    result = []
    for a in accounts:
        ancestors = []
        parent = a.parent
        while parent is not None:
            ancestors.append({
                'id': parent.id,
                'code': parent.code,
                'name': parent.name,
                'level': parent.level,
            })
            parent = parent.parent
        result.append({
            'id': a.id,
            'code': a.code,
            'name': a.name,
            'level': a.level,
            'parent_id': a.parent_id,
            'ancestors': ancestors,
        })
    return result


def _can_edit():
    """Peut modifier le plan (boutons + / edit / pause / delete)."""
    if current_user.is_admin():
        return True
    if not current_user.has_module('accounts'):
        return False
    return current_user.can_write_account()


def _allowed_ids():
    """None = tous ; sinon set d'IDs autorisés + ancêtres (pour afficher le chemin)."""
    base = current_user.allowed_account_ids()
    if base is None:
        return None
    allowed = set(base)
    # Ajouter les ancêtres pour le chemin hiérarchique
    from app.models.account import Account as Acc
    for aid in list(allowed):
        acc = Acc.query.get(aid)
        while acc and acc.parent_id:
            allowed.add(acc.parent_id)
            acc = acc.parent
    return allowed


def _filter_tree(accounts, allowed):
    if allowed is None:
        return accounts

    allowed_set = set(allowed)

    def node_visible(acc):
        if acc.id in allowed_set:
            return True
        return any(node_visible(c) for c in (acc.children or []))

    def filter_node(acc):
        if not node_visible(acc):
            return None
        class Node:
            pass
        n = Node()
        n.id = acc.id
        n.code = acc.code
        n.name = acc.name
        n.level = acc.level
        n.is_active = acc.is_active
        n.parent_id = acc.parent_id
        n.exercise_year = getattr(acc, 'exercise_year', None)
        kids = []
        for c in sorted(acc.children or [], key=lambda x: _sort_code_key(x.code)):
            child = filter_node(c)
            if child is not None:
                kids.append(child)
        n.children = kids
        if acc.id in allowed_set or kids:
            return n
        return None

    result = []
    for root in accounts:
        filtered = filter_node(root)
        if filtered is not None:
            result.append(filtered)
    return result


def _norm_code(code):
    d = str(code or '').replace(' ', '').replace('.', '').replace('-', '')
    if len(d) == 1:
        d = '0' + d
    elif len(d) == 3:
        d = '0' + d
    elif len(d) == 5:
        d = '0' + d
    elif len(d) == 8 and not d.startswith('0'):
        d = '0' + d
    return d


def _repair_duplicates():
    """Supprime les doublons de code normalisé (garde celui qui a des enfants)."""
    from collections import defaultdict
    groups = defaultdict(list)
    for a in Account.query.all():
        groups[_norm_code(a.code)].append(a)
    changed = False
    for code, items in groups.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda x: (0 if list(x.children or []) else 1, x.id))
        keep = items[0]
        if keep.code != code:
            keep.code = code
        for dup in items[1:]:
            for child in list(dup.children or []):
                child.parent_id = keep.id
            db.session.delete(dup)
            changed = True
    if changed:
        db.session.commit()


def _build_tree():
    """Racines = parent_id vide, sans doublon de code."""
    roots = Account.query.filter_by(parent_id=None).all()
    seen = set()
    unique = []
    for r in sorted(roots, key=lambda x: _sort_code_key(x.code)):
        if r.code in seen:
            continue
        seen.add(r.code)
        unique.append(r)
    return unique



def next_child_code(parent):
    """Prochain code fils (ou frère si feuille).
    Section2 → Groupe4 → Chapitre6 → Paragraphe8 → Compte11.
    """
    if not parent:
        return ''
    # + sur une feuille → frère sous le même parent
    if (getattr(parent, 'level', 0) or 0) >= 5 and parent.parent_id:
        parent = parent.parent or parent

    def norm(c):
        d = str(c or '').replace(' ', '').replace('.', '').replace('-', '')
        if len(d) == 8 and not d.startswith('0'):
            d = '0' + d
        if len(d) in (5, 7) and not d.startswith('0'):
            d = '0' + d
        return d

    prefix = norm(parent.code)
    children = Account.query.filter_by(parent_id=parent.id).all()
    max_n = 0
    for c in children:
        raw = norm(c.code)
        if raw.startswith(prefix) and len(raw) > len(prefix):
            try:
                max_n = max(max_n, int(raw[len(prefix):]))
            except ValueError:
                continue
        else:
            try:
                max_n = max(max_n, int(raw[-3:] if len(raw) >= 3 else raw))
            except ValueError:
                continue
    nxt = max_n + 1
    pl = getattr(parent, 'level', None) or 1
    # parent feuille-1 (paragraphe) → compte 3 chiffres
    if pl >= 4 or len(prefix) >= 8:
        p8 = prefix[:8].ljust(8, '0')
        return f'{p8}{nxt:03d}'
    if pl == 3 or len(prefix) == 6:
        return f'{prefix[:6]}{nxt:02d}'
    if pl == 2 or len(prefix) == 4:
        return f'{prefix[:4]}{nxt:02d}'
    return f'{prefix[:2]}{nxt:02d}'


def _sort_code_key(code):
    """Clé de tri hiérarchique : 01 < 02 < 03 < 01.01 < 01.02.03.001 …"""
    d = str(code or '').replace(' ', '').replace('.', '').replace('-', '')
    if not d:
        return '0' * 12
    # retirer préfixe année 2 chiffres si collé (26…)
    if len(d) >= 4 and d[:2].isdigit():
        yy = int(d[:2])
        if 20 <= yy <= 40 and len(d) in (10, 11):
            d = d[2:]
    # padding 0 initial selon longueur
    if len(d) == 1:
        d = '0' + d
    elif len(d) == 3:
        d = '0' + d
    elif len(d) == 5:
        d = '0' + d
    elif len(d) == 7:
        d = '0' + d
    elif len(d) == 8 and not d.startswith('0'):
        d = '0' + d
    return d.ljust(12, '0')


def _level_from_code(code):
    """1 Section(2) 2 Groupe(4) 3 Chapitre(6) 4 Paragraphe(8) 5 Compte(11 ou 9 legacy)."""
    n = len(str(code or '').replace('.', '').replace(' ', '').replace('-', ''))
    if n <= 2:
        return 1
    if n <= 4:
        return 2
    if n <= 6:
        return 3
    if n <= 8:
        return 4
    return 5


def _find_or_resolve_parent(code, exercise_year=None):
    """Trouve le parent le plus proche existant selon le préfixe du code."""
    code = _norm_code(code)
    for length in (8, 6, 4, 2):
        if len(code) > length:
            prefix = code[:length]
            q = Account.query.filter_by(code=prefix)
            if exercise_year is not None:
                q = q.filter_by(exercise_year=exercise_year)
            parent = q.first()
            if parent:
                return parent
    return None


def _sort_tree(nodes):
    """Trie récursivement l'arbre par code normalisé (0 initial)."""
    def key(n):
        return _sort_code_key(getattr(n, 'code', ''))
    nodes = sorted(list(nodes or []), key=key)
    result = []
    for n in nodes:
        # Node léger pour éviter d'écrire sur la relation SQLAlchemy
        class Node:
            pass
        nn = Node()
        for attr in ('id', 'code', 'name', 'level', 'is_active', 'parent_id', 'exercise_year', 'account_class'):
            setattr(nn, attr, getattr(n, attr, None))
        kids = getattr(n, 'children', None) or []
        nn.children = _sort_tree(list(kids))
        result.append(nn)
    return result


def _repair_leaf_parents():
    """Corrige les feuilles rattachées à d'autres feuilles → parent = paragraphe."""
    leaves = Account.query.filter(Account.level >= 5).all()
    changed = False
    for acc in leaves:
        p = acc.parent
        if p and (p.level or 0) >= 5:
            # remonter
            while p and (p.level or 0) >= 5:
                p = p.parent
            if p:
                acc.parent_id = p.id
                changed = True
            else:
                # essayer préfixe code
                code = str(acc.code).replace('.', '').replace(' ', '')
                if len(code) == 8:
                    code = '0' + code
                if len(code) >= 6:
                    pref = Account.query.filter_by(code=code[:6]).first()
                    if pref:
                        acc.parent_id = pref.id
                        changed = True
    if changed:
        db.session.commit()


def migrate_accounts_to_5_levels(exercise_year=None):
    """
    Migration 4 niveaux → 5 niveaux (sans casser les écritures).

    Structure cible :
      2 chiffres  → Section  (niv.1)
      4 chiffres  → Groupe   (niv.2)   [nouveau]
      6 chiffres  → Chapitre (niv.3)
      8 chiffres  → Paragraphe (niv.4)
      9 chiffres  → Compte legacy (niv.5)  [conservé tel quel]
     11 chiffres  → Compte (niv.5)

    Actions :
      1) Recalcule level selon la longueur du code
      2) Reconstruit parent_id via préfixe (même année d'exercice)
      3) Ne modifie PAS les codes (écritures / budgets restent valides)
    """
    q = Account.query
    if exercise_year is not None:
        q = q.filter_by(exercise_year=exercise_year)
    accounts = q.order_by(Account.code).all()
    stats = {
        'total': len(accounts),
        'level_changed': 0,
        'parent_changed': 0,
        'by_level': {1: 0, 2: 0, 3: 0, 4: 0, 5: 0},
    }
    # 1) niveaux
    for acc in accounts:
        code = _norm_code(acc.code)
        if not code:
            continue
        new_level = _level_from_code(code)
        if acc.level != new_level:
            acc.level = new_level
            stats['level_changed'] += 1
        stats['by_level'][new_level] = stats['by_level'].get(new_level, 0) + 1
    db.session.flush()
    # 2) parents
    for acc in accounts:
        code = _norm_code(acc.code)
        if not code or len(code) <= 2:
            if acc.parent_id is not None:
                acc.parent_id = None
                stats['parent_changed'] += 1
            continue
        parent = _find_or_resolve_parent(code, getattr(acc, 'exercise_year', None))
        # éviter cycle parent = soi-même
        if parent and parent.id == acc.id:
            parent = None
        new_pid = parent.id if parent else None
        if acc.parent_id != new_pid:
            acc.parent_id = new_pid
            stats['parent_changed'] += 1
    db.session.commit()
    # 3) feuilles rattachées à des feuilles
    _repair_leaf_parents()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    return stats


@accounts_bp.route('/migrate-5-levels', methods=['POST'])
@login_required
def migrate_5_levels():
    if not current_user.is_admin():
        flash('Réservé à l\'administrateur.', 'warning')
        return redirect(url_for('accounts.list_accounts'))
    year = request.form.get('exercise_year')
    yy = int(year) if (year or '').isdigit() else None
    try:
        stats = migrate_accounts_to_5_levels(yy)
        flash(
            f"Migration 5 niveaux terminée. "
            f"{stats['total']} comptes · niveaux modifiés : {stats['level_changed']} · "
            f"parents corrigés : {stats['parent_changed']} · "
            f"S:{stats['by_level'].get(1,0)} G:{stats['by_level'].get(2,0)} "
            f"C:{stats['by_level'].get(3,0)} P:{stats['by_level'].get(4,0)} "
            f"Cpt:{stats['by_level'].get(5,0)}",
            'success'
        )
    except Exception as e:
        db.session.rollback()
        flash(f'Erreur migration : {e}', 'danger')
    return redirect(url_for('accounts.list_accounts'))


@accounts_bp.route('/')
@login_required
def list_accounts():
    if not current_user.is_admin() and not current_user.has_module('accounts'):
        abort(403)
    try:
        _repair_leaf_parents()
        _repair_duplicates()
    except Exception:
        pass
    roots = _build_tree()
    allowed = _allowed_ids()
    roots = _filter_tree(roots, allowed)
    roots = _sort_tree(list(roots))
    can_edit = _can_edit()
    writable_ids = set()
    if current_user.is_admin():
        writable_ids = None  # tous
    else:
        for p in current_user.account_permissions:
            if p.allowed and getattr(p, 'can_write', False):
                writable_ids.add(p.account_id)
                # écriture sur un parent = sous-comptes aussi modifiables
                from app.models.account import Account as Acc
                stack = [p.account_id]
                while stack:
                    pid = stack.pop()
                    for ch in Acc.query.filter_by(parent_id=pid).all():
                        writable_ids.add(ch.id)
                        stack.append(ch.id)
    from datetime import date as _date
    return render_template(
        'accounts/list.html', roots=roots, can_edit=can_edit,
        writable_ids=writable_ids, plan_year=_date.today().year
    )


@accounts_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new_account():
    if not _can_edit():
        abort(403)

    parent_id = request.args.get('parent_id', type=int)
    parent = Account.query.get(parent_id) if parent_id else None
    # + sur une feuille → créer un frère sous le paragraphe
    if parent and (parent.level or 0) >= 5 and parent.parent:
        parent = parent.parent
    all_accounts = Account.query.order_by(Account.code).all()
    accounts_data = _accounts_json()
    suggested_code = next_child_code(parent) if parent else ''

    if request.method == 'POST':
        code = request.form.get('code', '').strip().replace(' ', '').replace('-', '').replace('.', '')
        if len(code) == 8 and not code.startswith('0'):
            code = '0' + code
        name = request.form.get('name', '').strip()
        parent_id_form = request.form.get('parent_id') or None
        account_class = request.form.get('account_class', 'finances')

        if not code or not name:
            flash('Code et intitulé sont obligatoires.', 'danger')
            return render_template('accounts/form.html', parent=parent, all_accounts=all_accounts, accounts_data=accounts_data, account=None, suggested_code='')

        # Format strict selon la longueur
        expected = {2: 'Section', 4: 'Groupe', 6: 'Chapitre', 8: 'Paragraphe', 9: 'Compte', 11: 'Compte'}
        if len(code) not in expected:
            flash(f'Format invalide pour le code « {code} ». Attendu : 2 (section), 4 (chapitre), 6 (paragraphe) ou 9 (compte) chiffres.', 'danger')
            return render_template('accounts/form.html', parent=parent, all_accounts=all_accounts, accounts_data=accounts_data, account=None, suggested_code='')

        parent_obj = None
        if parent_id_form:
            try:
                parent_obj = Account.query.get(int(parent_id_form))
            except (TypeError, ValueError):
                parent_obj = None
        if not parent_obj:
            parent_obj = _find_or_resolve_parent(code)

        # Parent obligatoire pour chapitre / paragraphe / compte
        # sauf si une chaîne de création est fournie (création multi-niveaux)
        chain_raw = request.form.get('create_chain', '').strip()
        has_chain = bool(chain_raw)
        if len(code) > 2 and not parent_obj and not has_chain:
            flash(f'Impossible de créer ce niveau : le parent n\'existe pas dans le plan.', 'danger')
            return render_template('accounts/form.html', parent=parent, all_accounts=all_accounts, accounts_data=accounts_data, account=None, suggested_code='')

        # Tous les niveaux supérieurs doivent exister (ou être dans la chaîne)
        chain_codes = set()
        if has_chain:
            try:
                import json as _json
                for item in _json.loads(chain_raw):
                    cc = str(item.get('code', '')).strip().replace(' ', '').replace('-', '').replace('.', '')
                    if cc:
                        chain_codes.add(cc)
            except Exception:
                pass
        required_prefixes = []
        if len(code) >= 9:
            required_prefixes = [code[:6], code[:4], code[:2]]
        elif len(code) >= 6:
            required_prefixes = [code[:4], code[:2]]
        elif len(code) >= 4:
            required_prefixes = [code[:2]]
        for pref in required_prefixes:
            if pref in chain_codes:
                continue
            if not Account.query.filter_by(code=pref).first():
                flash(f'Impossible de créer {code} : le niveau supérieur {pref} n\'existe pas et n\'est pas rempli.', 'danger')
                return render_template('accounts/form.html', parent=parent, all_accounts=all_accounts, accounts_data=accounts_data, account=None, suggested_code='')

        # Doublon : même code, quelle que soit l'année
        exists = None
        for a in Account.query.all():
            if _norm_code(a.code) == _norm_code(code):
                exists = a
                break
        if exists:
            flash(f'Le code {code} existe déjà (« {exists.name} »). Création de doublon interdite.', 'danger')
            return render_template('accounts/form.html', parent=parent, all_accounts=all_accounts, accounts_data=accounts_data, account=None, suggested_code='')

        # Un compte feuille (niv.4) ne peut pas être parent d'un autre compte
        # → remonter au paragraphe (niv.3) pour créer un frère
        while parent_obj and (parent_obj.level or 0) >= 5:
            parent_obj = parent_obj.parent

        # Compte 11 chiffres → parent paragraphe (8) ; legacy 9 → préfixe 6
        if len(code) >= 11:
            p8 = code[:8]
            pref = Account.query.filter_by(code=p8).first()
            if pref and (pref.level or 0) < 5:
                parent_obj = pref
        elif len(code) >= 9:
            p6 = code[:6]
            if len(p6) == 5:
                p6 = '0' + p6 if not p6.startswith('0') else p6
            pref = Account.query.filter_by(code=p6).first()
            if not pref and len(code) == 9 and code.startswith('0'):
                pref = Account.query.filter_by(code=code[1:7]).first()
            if pref and (pref.level or 0) < 5:
                parent_obj = pref

        level = _level_from_code(code)
        if parent_obj and (parent_obj.level or 0) < 5:
            level = max(level, (parent_obj.level or 0) + 1)
        else:
            level = _level_from_code(code)

        # Classe auto depuis section
        if code.startswith('01'):
            account_class = 'finances'
        elif code.startswith('02'):
            account_class = 'fonctionnement'

        from datetime import date as _date
        yy = _date.today().year % 100
        # Hériter l'année du parent si présent
        if parent_obj and getattr(parent_obj, 'exercise_year', None):
            yy = parent_obj.exercise_year
        acc = Account(
            code=code,
            name=name,
            level=level,
            parent_id=parent_obj.id if parent_obj else None,
            account_class=account_class,
            is_active=True,
            exercise_year=yy
        )

        # Mettre à jour les intitulés des niveaux supérieurs si fournis
        sec_name = request.form.get('sec_name', '').strip()
        grp_name = request.form.get('grp_name', '').strip()
        chap_name = request.form.get('chap_name', '').strip()
        par_name = request.form.get('par_name', '').strip()
        def _upd_name(code_prefix, name_val, lvl):
            if not name_val or not code_prefix:
                return
            try:
                node = Account.query.filter_by(code=code_prefix, exercise_year=yy).first()
            except Exception:
                node = Account.query.filter_by(code=code_prefix).first()
            if node and node.name != name_val:
                node.name = name_val
        if len(code) >= 2 and sec_name:
            _upd_name(code[:2].zfill(2) if len(code[:2]) < 2 else code[:2], sec_name, 1)
            _upd_name(code[:2], sec_name, 1)
        if len(code) >= 4 and grp_name:
            _upd_name(code[:4], grp_name, 2)
        if len(code) >= 6 and chap_name:
            _upd_name(code[:6], chap_name, 3)
        if len(code) >= 8 and par_name:
            _upd_name(code[:8], par_name, 4)

        db.session.add(acc)
        db.session.flush()

        # Créer aussi les niveaux intermédiaires manquants si fournis dans la chaîne
        import json
        chain_raw = request.form.get('create_chain', '').strip()
        if chain_raw:
            try:
                chain = json.loads(chain_raw)
            except Exception:
                chain = []
            prev = None
            for item in chain:
                ccode = str(item.get('code', '')).strip().replace(' ', '').replace('-', '').replace('.', '')
                cname = str(item.get('name', '')).strip()
                if not ccode or not cname or ccode == code:
                    continue
                existing = None
                for a in Account.query.all():
                    if _norm_code(a.code) == _norm_code(ccode):
                        existing = a
                        break
                if existing:
                    prev = existing
                    continue
                clevel = _level_from_code(ccode)
                cparent = _find_or_resolve_parent(ccode) or prev
                cclass = 'finances' if ccode.startswith('01') else ('fonctionnement' if ccode.startswith('02') else account_class)
                new_node = Account(
                    code=ccode, name=cname, level=clevel,
                    parent_id=cparent.id if cparent else None,
                    account_class=cclass, is_active=True, exercise_year=yy
                )
                db.session.add(new_node)
                db.session.flush()
                prev = new_node
            # Rattacher le compte principal au bon parent de la chaîne
            if prev and (acc.parent_id is None or (acc.parent and (acc.parent.level or 0) >= level)):
                acc.parent_id = prev.id

        db.session.commit()
        labels = {1: 'Section', 2: 'Groupe', 3: 'Chapitre', 4: 'Paragraphe', 5: 'Compte'}
        flash(f'{labels.get(level, "Élément")} {code} créé.', 'success')
        action = request.form.get('action', 'save')
        if action == 'successive':
            return redirect(url_for('accounts.new_account'))
        return redirect(url_for('accounts.list_accounts'))

    return render_template('accounts/form.html', parent=parent, all_accounts=all_accounts, accounts_data=accounts_data, account=None, suggested_code=suggested_code)


@accounts_bp.route('/<int:account_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_account(account_id):
    if not _can_edit():
        abort(403)
    if not current_user.is_admin() and not current_user.can_write_account(account_id):
        # écriture sur parent ou ce compte
        acc = Account.query.get_or_404(account_id)
        ok = current_user.can_write_account(account_id)
        if not ok and acc.parent_id:
            ok = current_user.can_write_account(acc.parent_id)
        if not ok:
            abort(403)

    account = Account.query.get_or_404(account_id)
    all_accounts = Account.query.filter(Account.id != account.id).order_by(Account.code).all()
    accounts_data = _accounts_json()

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        account_class = request.form.get('account_class', account.account_class)
        is_active = request.form.get('is_active') == 'on'

        if not name:
            flash('Intitulé obligatoire.', 'danger')
            return render_template('accounts/form.html', account=account, all_accounts=all_accounts, accounts_data=accounts_data, parent=account.parent, suggested_code='')

        account.name = name
        account.account_class = account_class
        account.is_active = is_active
        sec_name = request.form.get('sec_name', '').strip()
        grp_name = request.form.get('grp_name', '').strip()
        chap_name = request.form.get('chap_name', '').strip()
        par_name = request.form.get('par_name', '').strip()
        code_e = account.code or ''
        def _upd_name_e(code_prefix, name_val):
            if not name_val or not code_prefix:
                return
            node = Account.query.filter_by(code=code_prefix).first()
            if node and node.name != name_val:
                node.name = name_val
        if len(code_e) >= 2 and sec_name:
            _upd_name_e(code_e[:2], sec_name)
        if len(code_e) >= 4 and grp_name:
            _upd_name_e(code_e[:4], grp_name)
        if len(code_e) >= 6 and chap_name:
            _upd_name_e(code_e[:6], chap_name)
        if len(code_e) >= 6 and par_name:
            _upd_name_e(code_e[:6], par_name)
        db.session.commit()
        flash('Compte mis à jour.', 'success')
        return redirect(url_for('accounts.list_accounts'))

    return render_template('accounts/form.html', account=account, all_accounts=all_accounts, accounts_data=accounts_data, parent=account.parent, suggested_code='')


def _deactivate_recursive(account):
    account.is_active = False
    for child in list(account.children or []):
        _deactivate_recursive(child)


@accounts_bp.route('/<int:account_id>/deactivate', methods=['POST'])
@login_required
def deactivate_account(account_id):
    if not _can_edit():
        abort(403)
    account = Account.query.get_or_404(account_id)
    _deactivate_recursive(account)
    db.session.commit()
    flash(f'Compte {account.code} (et sous-comptes) désactivé(s).', 'warning')
    return redirect(url_for('accounts.list_accounts'))


@accounts_bp.route('/<int:account_id>/delete', methods=['POST'])
@login_required
def delete_account(account_id):
    if not _can_edit():
        abort(403)

    account = Account.query.get_or_404(account_id)
    code = account.code

    # Suppression récursive des enfants d'abord
    def delete_recursive(acc):
        for child in list(acc.children or []):
            delete_recursive(child)
        db.session.delete(acc)

    try:
        delete_recursive(account)
        db.session.commit()
        flash(f'Compte {code} supprimé définitivement.', 'success')
    except Exception as e:
        db.session.rollback()
        # Fallback: désactiver si contrainte FK (écritures liées)
        account = Account.query.get(account_id)
        if account:
            _deactivate_recursive(account)
            db.session.commit()
            flash(
                f'Impossible de supprimer {code} (écritures liées). '
                f'Le compte a été désactivé à la place.',
                'warning'
            )
        else:
            flash(f'Erreur lors de la suppression : {e}', 'danger')
    return redirect(url_for('accounts.list_accounts'))


def _flatten_tree(nodes):
    """Parcours profondeur d'abord, même ordre que l'affichage."""
    out = []
    for n in nodes or []:
        out.append(n)
        out.extend(_flatten_tree(getattr(n, 'children', None) or []))
    return out


@accounts_bp.route('/export')
@login_required
def export_accounts():
    if not current_user.is_admin() and not current_user.has_module('accounts'):
        abort(403)
    # Même construction / tri que la liste à l'écran
    try:
        _repair_leaf_parents()
    except Exception:
        pass
    roots = _build_tree()
    roots = _sort_tree(list(roots))
    accounts = _flatten_tree(roots)

    year = date.today().year
    yy = year % 100
    fmt_code = current_app.jinja_env.filters.get('format_code')

    def with_year(code):
        if not code:
            return ''
        if fmt_code:
            return fmt_code(code, yy)
        return str(code)

    output = io.StringIO()
    output.write('\ufeff')
    writer = csv.writer(output, delimiter=';')
    writer.writerow([f'Plan comptable: Exercice {year}'])
    writer.writerow([])
    writer.writerow(['Code', 'Intitulé', 'Niveau', 'Classe', 'Actif', 'Parent'])
    for a in accounts:
        parent_code = ''
        if getattr(a, 'parent_id', None):
            # parent déjà dans l'arbre ou via relation
            pcode = getattr(getattr(a, 'parent', None), 'code', None)
            if not pcode and a.parent_id:
                from app.models.account import Account as Acc
                p = Acc.query.get(a.parent_id)
                pcode = p.code if p else ''
            parent_code = with_year(pcode) if pcode else ''
        writer.writerow([
            with_year(a.code),
            a.name,
            a.level,
            a.account_class or '',
            'Oui' if a.is_active else 'Non',
            parent_code
        ])
    output.seek(0)
    filename = f'plan_comptable_{year}.csv'
    return Response(
        output.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename={filename}'}
    )
