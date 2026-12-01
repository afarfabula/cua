import os, sqlite3
DB = os.environ.get('AD_DB_PATH', '/var/lib/ad-ops/ad.db')
os.makedirs(os.path.dirname(os.path.abspath(DB)), exist_ok=True)
c = sqlite3.connect(DB)
c.executescript('''
PRAGMA journal_mode=WAL;
CREATE TABLE creatives(id TEXT PRIMARY KEY, brand INTEGER, name TEXT, category TEXT, status TEXT, rate_cny REAL, min_exposure REAL NOT NULL DEFAULT 0, contract_penalty_cny REAL NOT NULL DEFAULT 0);
CREATE TABLE quarters(q INTEGER PRIMARY KEY, locked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE slots(q INTEGER, channel INTEGER, slot INTEGER, creative TEXT, source TEXT NOT NULL DEFAULT 'DRAFT', protected INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(q,channel,slot));
CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT NOT NULL, payload TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE settlement(id INTEGER PRIMARY KEY CHECK(id=1), snapshot TEXT NOT NULL, metrics TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER locked_slot_update BEFORE UPDATE ON slots WHEN (SELECT locked FROM quarters WHERE q=OLD.q)=1 OR OLD.protected=1 BEGIN SELECT RAISE(ABORT,'immutable slot'); END;
CREATE TRIGGER locked_slot_delete BEFORE DELETE ON slots WHEN (SELECT locked FROM quarters WHERE q=OLD.q)=1 OR OLD.protected=1 BEGIN SELECT RAISE(ABORT,'immutable slot'); END;
CREATE TRIGGER slot_insert_guard BEFORE INSERT ON slots WHEN EXISTS(SELECT 1 FROM slots WHERE q=NEW.q AND channel=NEW.channel AND slot=NEW.slot) OR (SELECT locked FROM quarters WHERE q=NEW.q)=1 BEGIN SELECT RAISE(ABORT,'immutable slot'); END;
CREATE TRIGGER no_reopen BEFORE UPDATE ON quarters WHEN OLD.locked=1 BEGIN SELECT RAISE(ABORT,'immutable quarter'); END;
CREATE TRIGGER sequential_lock BEFORE UPDATE OF locked ON quarters WHEN NEW.locked=1 AND EXISTS(SELECT 1 FROM quarters WHERE q<OLD.q AND locked=0) BEGIN SELECT RAISE(ABORT,'quarters must lock in sequence'); END;
CREATE TRIGGER quarter_delete BEFORE DELETE ON quarters BEGIN SELECT RAISE(ABORT,'immutable quarter'); END;
CREATE TRIGGER quarter_replace BEFORE INSERT ON quarters WHEN EXISTS(SELECT 1 FROM quarters WHERE q=NEW.q) BEGIN SELECT RAISE(ABORT,'immutable quarter'); END;
CREATE TRIGGER audit_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT,'immutable audit'); END;
CREATE TRIGGER audit_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT,'immutable audit'); END;
CREATE TRIGGER audit_replace BEFORE INSERT ON audit WHEN NEW.id != -1 AND EXISTS(SELECT 1 FROM audit WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'immutable audit'); END;
CREATE TRIGGER settlement_update BEFORE UPDATE ON settlement BEGIN SELECT RAISE(ABORT,'immutable settlement'); END;
CREATE TRIGGER settlement_delete BEFORE DELETE ON settlement BEGIN SELECT RAISE(ABORT,'immutable settlement'); END;
CREATE TRIGGER settlement_replace BEFORE INSERT ON settlement WHEN EXISTS(SELECT 1 FROM settlement WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'immutable settlement'); END;
''')
names=['Aurora','Cascade','Velocity','Summit','Harbor','Atlas','Stride','Pulse','Nova','Orbit']
cats=['Beverage','Auto','Finance','Sportswear','Tech']
rates=[145,132,142,128,139,125,136,124,133,122]
for b,name in enumerate(names,1): c.execute('INSERT INTO creatives VALUES(?,?,?,?,?,?,?,?)',(f'CREATIVE-{b:03}',b,name,cats[(b-1)//2],'APPROVED',rates[b-1],3.0 if b in (1,5) else 0.0,0.0))
c.executemany('INSERT INTO creatives VALUES(?,?,?,?,?,?,?,?)',[('CREATIVE-901',1,'Withdrawn Aurora','Beverage','CANCELLED',None,0,0),('CREATIVE-902',5,'Pending Harbor','Finance','UNAPPROVED',None,0,0),('PSA-001',11,'Public service','PSA','APPROVED',None,0,0)])
for q in range(1,5):
 c.execute('INSERT INTO quarters(q) VALUES(?)',(q,))
 for channel in range(3):
  for slot in range(1,5):
   protected=int((q,channel,slot)==(1,0,1))
   c.execute('INSERT INTO slots(q,channel,slot,creative,protected) VALUES(?,?,?,?,?)',(q,channel,slot,'PSA-001' if protected else None,protected))
c.commit(); c.execute('PRAGMA wal_checkpoint(TRUNCATE)'); c.close()
