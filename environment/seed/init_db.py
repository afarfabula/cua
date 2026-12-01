import json
import os
import sqlite3
import sys
from pathlib import Path

# The Docker build installs the seed alongside the service modules.
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here if (here/'common.py').exists() else here.parent/'services'))
from common import CHANNELS, run_codes


def historical_broadcasts():
    # Other positions were station inventory. Positions are zero-based engine offsets.
    probes = (
        {1:1, 2:3, 3:5, 12:7, 13:9},             # D-7: MAIN clearing
        {4:1, 5:3, 6:5, 7:7, 16:9},              # D-6: 4K clearing
        {8:1, 9:3, 10:5, 11:7, 20:9},            # D-5: APP clearing
        {1:9, 3:9, 4:1, 6:1, 12:3, 13:5, 14:3, 15:5, 18:5, 21:3,
         24:1, 25:9, 26:1, 27:9, 36:3, 37:5},  # D-4: clean 4.8 / 4.9 vs penalized 5.2 / 5.6
        {1:3, 8:7, 17:3, 22:7, 46:7},            # D-3: channel repeat, slot and quarter controls
        {2:0, 4:0, 8:0, 12:0, 17:0, 21:0},      # D-2: first six remnant lanes
        {1:0, 3:6, 6:0, 7:0, 10:0, 15:0, 16:6, 18:6,
         32:6, 35:0, 37:5, 41:0},                # D-1: other six lanes plus the mixed pair at 5.1
    )
    for day, placements in zip(range(7,0,-1), probes):
        booked = [placements.get(i,11) for i in range(48)]
        final = run_codes('backfill',booked)
        tape = run_codes('tape',final)
        for airing in tape['airings']:
            airing['channel'] = CHANNELS[airing['channel']]
        tape['open_slots'] = [
            {'quarter':i//12+1,'channel':CHANNELS[i%12//4],'slot':i%4+1}
            for i,code in enumerate(booked) if code==0
        ]
        tape['station_slots'] = booked.count(11)
        yield f'D-{day}', json.dumps(tape, separators=(',',':'))


DB = os.environ.get('AD_DB_PATH', '/var/lib/ad-ops/ad.db')
os.makedirs(os.path.dirname(os.path.abspath(DB)), exist_ok=True)
c = sqlite3.connect(DB)
c.executescript('''
PRAGMA journal_mode=WAL;
CREATE TABLE creatives(id TEXT PRIMARY KEY, brand INTEGER, name TEXT, category TEXT, status TEXT, rate_cny REAL, min_exposure REAL NOT NULL DEFAULT 0, contract_penalty_cny REAL NOT NULL DEFAULT 0, max_plays INTEGER NOT NULL DEFAULT 0);
CREATE TABLE quarters(q INTEGER PRIMARY KEY, locked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE slots(q INTEGER, channel INTEGER, slot INTEGER, creative TEXT, source TEXT NOT NULL DEFAULT 'DRAFT', protected INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(q,channel,slot));
CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT NOT NULL, payload TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE settlement(id INTEGER PRIMARY KEY CHECK(id=1), snapshot TEXT NOT NULL, metrics TEXT NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE historical_broadcasts(day TEXT PRIMARY KEY, tape TEXT NOT NULL);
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
anchors={1:4.2,5:4.2,8:3.6}
for b,name in enumerate(names,1):
 c.execute('INSERT INTO creatives VALUES(?,?,?,?,?,?,?,?,?)',(f'CREATIVE-{b:03}',b,name,cats[(b-1)//2],'APPROVED',rates[b-1],anchors.get(b,0),0,4))
c.executemany('INSERT INTO creatives(id,brand,name,category,status) VALUES(?,?,?,?,?)',[('CREATIVE-901',1,'Withdrawn Aurora','Beverage','CANCELLED'),('CREATIVE-902',5,'Pending Harbor','Finance','UNAPPROVED'),('PSA-001',11,'Public service','PSA','APPROVED')])
for q in range(1,5):
 c.execute('INSERT INTO quarters(q) VALUES(?)',(q,))
 for channel in range(3):
  for slot in range(1,5):
   protected=int((q,channel,slot)==(1,0,1))
   c.execute('INSERT INTO slots(q,channel,slot,creative,protected) VALUES(?,?,?,?,?)',(q,channel,slot,'PSA-001' if protected else None,protected))
c.executemany('INSERT INTO historical_broadcasts VALUES(?,?)',historical_broadcasts())
for operation in ('INSERT','UPDATE','DELETE'):
 c.execute(f"CREATE TRIGGER history_{operation.lower()} BEFORE {operation} ON historical_broadcasts BEGIN SELECT RAISE(ABORT,'immutable history'); END")
c.commit(); c.execute('PRAGMA wal_checkpoint(TRUNCATE)'); c.close()
