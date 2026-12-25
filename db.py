import json, re, secrets, sqlite3, time

con = None
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DEFAULTS = {
    "msg_sucesso": "✅ {user}, você resgatou **{produto}**. Expira: {expira}",
    "msg_invalida": "❌ Key inválida.",
    "msg_usada": "❌ Essa key já foi usada.",
    "msg_expirada": "⌛ Essa key passou da validade.",
    "msg_fim": "Seu VIP **{produto}** terminou.",
    "painel_titulo": "Seja VIP",
    "painel_desc": "Clique no botão abaixo e informe sua key.",
    "painel_cor": "#F1C40F",
    "painel_imagem": "",
    "painel_botao": "🔑 Resgatar key",
    "log_channel": "",
}

def init(path="vip.db"):
    global con
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript("""
    CREATE TABLE IF NOT EXISTS config(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE,
        kind TEXT, duration INTEGER, role_id INTEGER, category_id INTEGER, user_limit INTEGER,
        active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS keys(code TEXT PRIMARY KEY, product_id INTEGER, duration INTEGER,
        created INTEGER, valid_until INTEGER, used_by INTEGER, used_at INTEGER);
    CREATE TABLE IF NOT EXISTS grants(id INTEGER PRIMARY KEY, user_id INTEGER, product_id INTEGER,
        expires INTEGER, channel_id INTEGER, allowed TEXT DEFAULT '[]', active INTEGER DEFAULT 1);
    """)

def q(sql, *args):
    with con:
        return con.execute(sql, args).fetchall()

def one(sql, *args):
    rows = q(sql, *args)
    return rows[0] if rows else None

def get(key):
    row = one("SELECT v FROM config WHERE k=?", key)
    return row["v"] if row else DEFAULTS[key]

def put(key, value):
    q("INSERT INTO config VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", key, value)

def parse_duration(text):
    """Seconds; None means permanent. Raises ValueError."""
    t = text.strip().lower().replace(" ", "")
    if t in ("permanente", "perm"):
        return None
    if not re.fullmatch(r"(\d+[dhm])+", t):
        raise ValueError("Use 30d, 12h, 45m, 1d12h ou permanente.")
    total = sum(int(n) * {"d": 86400, "h": 3600, "m": 60}[u] for n, u in re.findall(r"(\d+)([dhm])", t))
    if not 0 < total <= 3650 * 86400:
        raise ValueError("A duração deve ficar entre 1m e 3650d.")
    return total

def new_expiry(old, duration, now):
    if duration is None:
        return None
    return max(old or now, now) + duration

def stamp(expires):
    return "nunca" if expires is None else f"<t:{expires}:f> (<t:{expires}:R>)"

def make_keys(product_id, duration, amount, valid_for):
    now = int(time.time())
    until = None if valid_for is None else now + valid_for
    codes = ["VIP-" + "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(3))
             for _ in range(amount)]
    with con:
        con.executemany("INSERT INTO keys(code,product_id,duration,created,valid_until) VALUES(?,?,?,?,?)",
                        [(c, product_id, duration, now, until) for c in codes])
    return codes

def check_key(code):
    """Returns (row, None) or (None, message_config_name)."""
    row = one("SELECT k.*, p.name, p.kind, p.role_id, p.category_id, p.user_limit FROM keys k "
              "JOIN products p ON p.id=k.product_id WHERE k.code=? AND p.active=1", code.strip().upper())
    if not row:
        return None, "msg_invalida"
    if row["used_by"] is not None:
        return None, "msg_usada"
    if row["valid_until"] is not None and row["valid_until"] <= time.time():
        return None, "msg_expirada"
    return row, None

def commit_redeem(code, user_id, grant_id, product_id, expires, channel_id):
    with con:
        con.execute("UPDATE keys SET used_by=?, used_at=? WHERE code=?", (user_id, int(time.time()), code))
        if grant_id:
            con.execute("UPDATE grants SET expires=?, channel_id=? WHERE id=?", (expires, channel_id, grant_id))
        else:
            con.execute("INSERT INTO grants(user_id,product_id,expires,channel_id) VALUES(?,?,?,?)",
                        (user_id, product_id, expires, channel_id))

def grants_of(user_id):
    return q("SELECT g.*, p.name, p.kind, p.role_id, p.category_id, p.user_limit FROM grants g "
             "JOIN products p ON p.id=g.product_id WHERE g.user_id=? AND g.active=1", user_id)

def grant(grant_id):
    return one("SELECT g.*, p.name, p.kind, p.role_id, p.category_id, p.user_limit FROM grants g "
               "JOIN products p ON p.id=g.product_id WHERE g.id=? AND g.active=1", grant_id)

def allowed(g):
    return json.loads(g["allowed"])
