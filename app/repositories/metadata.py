"""SQLite is the source of truth. All variants and row provenance survive imports."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

class MetadataRepository:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS records (
              id TEXT PRIMARY KEY, coding_type TEXT, source_version TEXT, clinical_code TEXT,
              clinical_name TEXT, additional_code TEXT, insurance_code TEXT, insurance_name TEXT, notes TEXT,
              raw_clinical_code TEXT, code_field TEXT);
            CREATE INDEX IF NOT EXISTS code_lookup ON records(coding_type,source_version,clinical_code);
            CREATE TABLE IF NOT EXISTS origins (
              record_id TEXT, source_file TEXT, sheet TEXT, row_number INTEGER, file_hash TEXT,
              PRIMARY KEY(record_id,source_file,sheet,row_number));
            CREATE TABLE IF NOT EXISTS version_maps (
              id TEXT PRIMARY KEY, coding_type TEXT, source_version TEXT, target_version TEXT,
              source_code TEXT, source_name TEXT, target_code TEXT, target_name TEXT,
              raw_json TEXT, source_file TEXT, sheet TEXT, row_number INTEGER);
            CREATE TABLE IF NOT EXISTS manifests (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, kind TEXT, status TEXT, result TEXT);
            ''')
            columns={r[1] for r in db.execute('PRAGMA table_info(records)')}
            for column in ('raw_clinical_code','code_field'):
                if column not in columns: db.execute(f'ALTER TABLE records ADD COLUMN {column} TEXT')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=60)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally: db.close()

    def import_rows(self, records, maps, source_file, version, mode):
        with self.connection() as db:
            if mode == 'replace':
                # Replace only this version; a deliberate full snapshot operation.
                db.execute('DELETE FROM origins WHERE record_id IN (SELECT id FROM records WHERE source_version=?)', (version,))
                db.execute('DELETE FROM records WHERE source_version=?', (version,))
                db.execute('DELETE FROM version_maps WHERE source_version=?', (version,))
            # A reimport updates this file's rows, leaving other source files intact.
            db.execute('DELETE FROM origins WHERE source_file=? AND record_id IN (SELECT id FROM records WHERE source_version=?)', (source_file, version))
            db.execute('DELETE FROM version_maps WHERE source_file=? AND source_version=?', (source_file, version))
            for record, origin in records:
                db.execute('INSERT OR IGNORE INTO records VALUES (?,?,?,?,?,?,?,?,?,?,?)', tuple(record.values()))
                db.execute('INSERT OR REPLACE INTO origins VALUES (?,?,?,?,?)', (record['id'], *origin))
            for m in maps:
                db.execute('INSERT OR REPLACE INTO version_maps VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', tuple(m.values()))
            db.execute('DELETE FROM records WHERE id NOT IN (SELECT record_id FROM origins)')

    def all(self, kind, version):
        with self.connection() as db:
            return [dict(r) for r in db.execute('SELECT * FROM records WHERE coding_type=? AND source_version=? ORDER BY clinical_code,id', (kind, version))]

    def exact(self, kind, code, version):
        with self.connection() as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM records WHERE coding_type=? AND clinical_code=? AND source_version=? ORDER BY id', (kind, code, version))]
            for r in rows:
                r['sources'] = [dict(o) for o in db.execute('SELECT source_file,sheet,row_number,file_hash FROM origins WHERE record_id=? ORDER BY source_file,sheet,row_number', (r['id'],))]
            return rows

    def record_by_id(self, candidate_id, kind, version):
        """Read one stable record ID scoped to type and data version."""
        with self.connection() as db:
            row = db.execute('SELECT * FROM records WHERE id=? AND coding_type=? AND source_version=?',
                             (candidate_id, kind, version)).fetchone()
            if row is None:
                return None
            result = dict(row)
            result['sources'] = [dict(o) for o in db.execute(
                'SELECT source_file,sheet,row_number,file_hash FROM origins WHERE record_id=? ORDER BY source_file,sheet,row_number',
                (candidate_id,))]
            return result

    def fingerprint(self, kind, version):
        with self.connection() as db:
            return digest([r[0] for r in db.execute('SELECT id FROM records WHERE coding_type=? AND source_version=? ORDER BY clinical_code,id',(kind,version))])

    def by_ids(self,kind,version,ids):
        if not ids: return []
        with self.connection() as db:
            marks=','.join('?' for _ in ids)
            return [dict(r) for r in db.execute(f'SELECT * FROM records WHERE coding_type=? AND source_version=? AND id IN ({marks})',(kind,version,*ids))]

    def get_manifest(self, key):
        with self.connection() as db:
            row = db.execute('SELECT value FROM manifests WHERE key=?', (key,)).fetchone()
            return json.loads(row[0]) if row else None

    def put_manifest(self, key, value):
        with self.connection() as db:
            db.execute('INSERT OR REPLACE INTO manifests VALUES (?,?)', (key, json.dumps(value)))

    def statistics(self):
        with self.connection() as db:
            counts = [dict(r) for r in db.execute('SELECT coding_type,source_version,COUNT(*) records,COUNT(DISTINCT clinical_code) codes FROM records GROUP BY coding_type,source_version')]
            conflicts = [dict(r) for r in db.execute('SELECT coding_type,source_version,clinical_code,COUNT(*) variants FROM records GROUP BY coding_type,source_version,clinical_code HAVING COUNT(*)>1')]
            return {'datasets': counts, 'conflicts': conflicts, 'cross_version_mappings': db.execute('SELECT COUNT(*) FROM version_maps').fetchone()[0]}

    def convert_version(self, kind, code, source, target):
        with self.connection() as db:
            return [dict(r) for r in db.execute('SELECT * FROM version_maps WHERE coding_type=? AND source_code=? AND source_version=? AND target_version=?', (kind, code, source, target))]

    def save_task(self, task_id, kind, status, result=None):
        with self.connection() as db:
            db.execute('INSERT OR REPLACE INTO tasks VALUES (?,?,?,?)', (task_id, kind, status, json.dumps(result, ensure_ascii=False)))

    def task(self, task_id):
        with self.connection() as db:
            row = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row: return None
            return {**dict(row), 'result': json.loads(row['result'])}

    def recover_tasks(self):
        with self.connection() as db:
            db.execute("UPDATE tasks SET status='interrupted',result=? WHERE status IN ('queued','running')", (json.dumps({'code': 'service_restarted'}),))
