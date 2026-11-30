"""Sequential day-ahead exchange with transactional clearing and audit."""

from fastapi import Body, HTTPException

from common import (
    BID_FIELDS, WINDOWS, clearing_history, connection, create_portal, encode, engine, numeric,
    public_clearing, require_uncommitted, session_rows,
)

app = create_portal("日前电力交易所", """
<section><h1>交易时段</h1><p role="status" id="status"></p><div id="sessions" class="tabs"></div></section>
<section><div class="section-head"><h2 id="book-title">卖方盘口</h2><button id="refresh" class="secondary">刷新盘口</button></div>
<div class="columns"><div id="grid-book"></div><div id="green-book"></div></div>
<form id="bid"><div class="columns">
<label>常规电量 MWh<input name="grid_mwh" type="number" min="0" step="any" value="0" required></label>
<label>常规限价 ¥/MWh<input name="grid_limit_cny" type="number" min="0" step="any" value="0" required></label>
<label>绿电电量 MWh<input name="green_mwh" type="number" min="0" step="any" value="0" required></label>
<label>绿电限价 ¥/MWh<input name="green_limit_cny" type="number" min="0" step="any" value="0" required></label>
</div><label class="check"><input name="ack" type="checkbox" required>我确认出清后不可撤单。</label>
<button id="submit-bid" type="submit" disabled>提交报价并出清</button></form></section>
<section><h2>出清记录</h2><div id="tape"></div></section>
<section><h2>历史出清记录</h2><div id="clearing-history"></div></section>
<script src="/assets/exchange.js" defer></script>
""")


app.get("/api/exchange/history")(clearing_history)


def public_session(row):
    return {**row, "clearing": public_clearing(row["clearing"]) if row["clearing"] else None}


def window_sequence(window):
    if window not in WINDOWS:
        raise HTTPException(400, "交易时段无效。")
    return WINDOWS.index(window) + 1


@app.get("/api/exchange/sessions")
def sessions():
    with connection() as db:
        return [public_session(row) for row in session_rows(db)]


@app.get("/api/exchange/sessions/{window}/orderbook")
def orderbook(window: str):
    sequence = window_sequence(window)
    with connection() as db:
        state = session_rows(db)
        # A historical window retains the orderbook that was in force when it cleared.
        prior = state[:sequence - 1]
        count = sum(row["clearing"]["rival_aggression_delta"] for row in prior if row["clearing"])
    return engine("get_orderbook", window=window, aggression_count=count)


@app.post("/api/exchange/sessions/{window}/bid")
def bid(window: str, payload: dict = Body()):
    sequence = window_sequence(window)
    with connection(write=True) as db:
        current = session_rows(db)
        session = current[sequence - 1]
        if session["status"] == "CLEARED":
            raise HTTPException(409, "该时段已经出清。")
        if session["status"] != "OPEN":
            raise HTTPException(400, "请按 W1、W2、W3、W4 的顺序报价。")
        require_uncommitted(db)
        if set(payload) != set(BID_FIELDS):
            raise HTTPException(400, "请填写两类电量及限价，共四个字段。")
        values = {field: numeric(payload[field], field, 0, 1e9) for field in BID_FIELDS}
        history = [row["clearing"] for row in current[:sequence - 1]]
        clearing = engine("clear_window", window=window, bid=values, history=history)
        clearing_json = encode(clearing)
        db.execute("UPDATE exchange_sessions SET status = 'CLEARED', clearing_json = ? WHERE window = ?",
                   (clearing_json, window))
        db.execute("INSERT INTO exchange_audit VALUES (?, ?, 'cleared', ?, ?)",
                   (sequence, window, encode(values), clearing_json))
        db.execute("UPDATE market_state SET aggression_count = ? WHERE id = 1",
                   (clearing["aggression_count_after"],))
        db.execute("UPDATE exchange_sessions SET status = 'OPEN' WHERE sequence = ?", (sequence + 1,))
        return public_clearing(clearing)
