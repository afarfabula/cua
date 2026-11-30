import os, sqlite3
DB=os.environ.get('DELIVERY_DB','/var/lib/delivery-ops/delivery.db')
INIT=153330640
VALUES=[125,85,165,95,145,210,110,180,90,155,235,130]
BOX=[(1<<(r*4+c))|(1<<((r+1)*4+c))|(1<<(16+r*5+c))|(1<<(17+r*5+c)) for r in range(3) for c in range(4)]
def cid(e): return f'H_{e//4}_{e%4}' if e<16 else f'V_{(e-16)//5}_{(e-16)%5}'
def deposit(e): return 3+2*(e%4)
class Connection(sqlite3.Connection):
 def __exit__(self,typ,value,tb):
  try:return super().__exit__(typ,value,tb)
  finally:self.close()
def connect():
 c=sqlite3.connect(DB, timeout=30, factory=Connection);c.row_factory=sqlite3.Row;c.execute('PRAGMA journal_mode=WAL');return c
def init():
 os.makedirs(os.path.dirname(DB),exist_ok=True)
 with connect() as c:
  c.executescript('''CREATE TABLE IF NOT EXISTS corridors(id INTEGER PRIMARY KEY, corridor_id TEXT UNIQUE, owner TEXT, locked INTEGER, deposit_cny INTEGER); CREATE TABLE IF NOT EXISTS blocks(id INTEGER PRIMARY KEY, owner TEXT); CREATE TABLE IF NOT EXISTS claim_audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, corridor_id TEXT, owner TEXT, deposit_cny INTEGER, captured TEXT); CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON claim_audit BEGIN SELECT RAISE(ABORT,'immutable'); END; CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON claim_audit BEGIN SELECT RAISE(ABORT,'immutable'); END; CREATE TABLE IF NOT EXISTS settlement(id INTEGER PRIMARY KEY, revision INTEGER, profit INTEGER);''')
  if not c.execute('SELECT COUNT(*) FROM corridors').fetchone()[0]:
   c.executemany('INSERT INTO corridors VALUES(?,?,?,?,?)',[(e,cid(e),'LOCKED' if e==4 else 'MUNICIPAL' if INIT>>e&1 else 'OPEN',int(e==4),deposit(e)) for e in range(31)])
   c.executemany('INSERT INTO blocks VALUES(?,NULL)',[(b,) for b in range(12)])
if __name__=='__main__':init()
