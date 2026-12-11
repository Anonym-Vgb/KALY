#!/usr/bin/env python3
"""Outil d'administration des accès (à lancer par le responsable du site, jamais exposé sur le web).

Il agit sur la base choisie par l'environnement : SQLite par défaut (VAGABOND_DB), PostgreSQL si
DATABASE_URL est défini. Aucun mot de passe n'est écrit dans le code : il est saisi au clavier.

  python manage_access.py status
  python manage_access.py reset-access            # coupe sessions, verrouillages et MFA ; garde les comptes
  python manage_access.py set-owner-password NOM   # nouveau mot de passe pour le propriétaire NOM
  python manage_access.py purge-users             # supprime TOUS les comptes (et leurs données) puis
                                                  # libère le poste de propriétaire pour /register
"""
import argparse, getpass, sys

import app as campus

SECURITY_TABLES = ('login_sessions', 'login_attempt_limits', 'owner_pin_attempts', 'owner_security_settings')

def _count(c, sql, args=()):
    return c.execute(sql, args).fetchone()[0]

def cmd_status(c, _):
    print('Comptes par rôle / statut :')
    for row in c.execute('SELECT role,status,COUNT(*) AS n FROM users GROUP BY role,status ORDER BY role,status').fetchall():
        print(f"  {row['role']:<8} {row['status']:<10} {row['n']}")
    print('Propriétaires :', ', '.join(r['username'] for r in c.execute("SELECT username FROM users WHERE role='owner'").fetchall()) or 'aucun')
    print('Sessions actives :', _count(c, 'SELECT COUNT(*) FROM login_sessions'))
    print('Clé propriétaire configurée :', 'oui' if campus.owner_registration_pin_ready() else 'NON (définis VAGABOND_OWNER_REGISTRATION_PIN, 10 caractères minimum)')

def cmd_reset_access(c, args):
    if not args.yes and input('Couper toutes les sessions, verrouillages et MFA ? (oui/non) ').strip().lower() != 'oui':
        return print('Annulé.')
    for table in SECURITY_TABLES:
        c.execute(f'DELETE FROM {table}')
    c.commit()
    print('Terminé : tout le monde devra se reconnecter ; les comptes et les contenus sont conservés.')

def cmd_set_owner_password(c, args):
    owner = c.execute("SELECT id,username FROM users WHERE username=? AND role='owner'", (args.username.strip().lower(),)).fetchone()
    if not owner:
        return sys.exit(f"Aucun propriétaire nommé « {args.username} ». Lance « status » pour voir les comptes.")
    password = getpass.getpass('Nouveau mot de passe (10 caractères minimum) : ')
    if len(password) < 10 or password != getpass.getpass('Confirme le mot de passe : '):
        return sys.exit('Mot de passe trop court ou différent de la confirmation. Rien n’a été modifié.')
    c.execute("UPDATE users SET password_hash=?,status='approved' WHERE id=?", (campus.generate_password_hash(password), owner['id']))
    for table in ('login_sessions', 'owner_security_settings'):
        c.execute(f'DELETE FROM {table} WHERE user_id=?', (owner['id'],))
    c.execute('DELETE FROM login_attempt_limits'); c.execute('DELETE FROM owner_pin_attempts')
    c.commit()
    print(f"Mot de passe de « {owner['username']} » remplacé ; sessions, MFA et verrouillages réinitialisés. Tu peux te connecter.")

def cmd_purge_users(c, args):
    total = _count(c, 'SELECT COUNT(*) FROM users')
    print(f'ATTENTION : {total} compte(s) et leurs données (messages, devoirs, résultats, séances…) vont être supprimés.')
    print('Fais d’abord une sauvegarde de la base. Les cours et leçons créés par ces comptes peuvent être supprimés aussi.')
    if input('Tape EFFACER pour confirmer : ').strip() != 'EFFACER':
        return print('Annulé.')
    try:
        for table in SECURITY_TABLES:
            c.execute(f'DELETE FROM {table}')
        c.execute('DELETE FROM users')
        c.commit()
    except Exception as exc:  # une contrainte de clé étrangère peut bloquer : on n'efface alors rien
        c.rollback()
        return sys.exit(f'Suppression impossible, rien n’a été modifié : {exc}')
    print('Tous les comptes sont supprimés. Définis VAGABOND_OWNER_REGISTRATION_PIN, ouvre /register, coche « propriétaire » et saisis la clé.')

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('status')
    reset = sub.add_parser('reset-access'); reset.add_argument('--yes', action='store_true')
    setpw = sub.add_parser('set-owner-password'); setpw.add_argument('username')
    sub.add_parser('purge-users')
    args = parser.parse_args()
    with campus.app.app_context():
        campus.init_db()
        c = campus.get_db()
        {'status': cmd_status, 'reset-access': cmd_reset_access, 'set-owner-password': cmd_set_owner_password, 'purge-users': cmd_purge_users}[args.command](c, args)

if __name__ == '__main__':
    main()
