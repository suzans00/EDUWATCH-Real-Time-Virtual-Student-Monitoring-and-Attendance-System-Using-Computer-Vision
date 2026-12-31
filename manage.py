"""
EDUWatch maintenance commands (run in the project folder with the virtual environment active):

    python manage.py db-check        report database problems (changes nothing)
    python manage.py db-fix          full backup first, then safe fixes (duplicates, stale meetings, broken links)
    python manage.py backup          full SQL backup into the backups folder
    python manage.py maintenance     run recording housekeeping once (interrupted / expired recordings)
    python manage.py fix-recordings  give earlier recordings their length so players can show it and seek
"""
import sys

from app import create_app


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'help'
    if cmd not in ('db-check', 'db-fix', 'backup', 'maintenance', 'fix-recordings'):
        print(__doc__)
        return 0 if cmd in ('help', '-h', '--help') else 2
    app = create_app({'TESTING': True})            # TESTING: no background thread for a one-off command
    from app import dbtools, maintenance
    with app.app_context():
        if cmd == 'db-check':
            problems = 0
            for item in dbtools.check():
                mark = 'OK ' if item['count'] == 0 else ('FIX' if item['fixable'] else '!! ')
                print(f"[{mark}] {item['title']}: {item['count']}" + (f"  ({item['detail']})" if item['count'] and item['detail'] else ''))
                problems += item['count'] if item['fixable'] else 0
            print('\nRun "python manage.py db-fix" to fix the items marked FIX (a full backup is made first).' if problems
                  else '\nNothing to fix.')
        elif cmd == 'db-fix':
            path, done = dbtools.fix()
            print(f'Backup written to {path}')
            for line in done:
                print(' -', line)
        elif cmd == 'fix-recordings':
            from app import recordings
            rows = recordings.repair_all()
            for rid, how in rows:
                print(f' - recording {rid}: {how}')
            print(f'{len(rows)} recording(s) checked.' if rows else 'No saved recordings.')
        elif cmd == 'backup':
            print(f'Backup written to {dbtools.backup()}')
        else:
            print(maintenance.run_once(app))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
