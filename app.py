from flask import Flask, render_template, request, jsonify
import sqlite3, os, json
from datetime import datetime

app = Flask(__name__)
DB = '/data/paintball.db'

# ── Database ──────────────────────────────────────────────────────────────

def get_db():
    os.makedirs('/data', exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as db:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS games (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                winner    TEXT,
                your_hits INTEGER DEFAULT 0,
                her_hits  INTEGER DEFAULT 0,
                rounds    INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS rounds (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id     INTEGER,
                round_num   INTEGER,
                your_hide   INTEGER,
                your_shoot  INTEGER,
                her_hide    INTEGER,
                her_shoot   INTEGER,
                you_scored  INTEGER,
                she_scored  INTEGER,
                created_at  TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(game_id) REFERENCES games(id)
            );
        ''')

init_db()

# ── Stats & Recommendation ────────────────────────────────────────────────

def compute_stats():
    with get_db() as db:
        rows = db.execute('SELECT * FROM rounds').fetchall()

    total = len(rows)
    if total == 0:
        return None

    her_hide_counts  = [0, 0, 0]
    her_shoot_counts = [0, 0, 0]
    combo_counts     = {}   # (her_hide, her_shoot) → count
    your_hide_counts = [0, 0, 0]
    your_shoot_counts= [0, 0, 0]
    you_scored_total = 0
    she_scored_total = 0

    for r in rows:
        her_hide_counts[r['her_hide'] - 1]   += 1
        her_shoot_counts[r['her_shoot'] - 1] += 1
        your_hide_counts[r['your_hide'] - 1] += 1
        your_shoot_counts[r['your_shoot']-1] += 1
        combo = (r['her_hide'], r['her_shoot'])
        combo_counts[combo] = combo_counts.get(combo, 0) + 1
        you_scored_total  += r['you_scored']
        she_scored_total  += r['she_scored']

    # Percentages
    her_hide_pct  = [round(c / total * 100) for c in her_hide_counts]
    her_shoot_pct = [round(c / total * 100) for c in her_shoot_counts]

    # Recommendations
    # Best place to SHOOT: where she hides most
    best_shoot = her_hide_pct.index(max(her_hide_pct)) + 1
    # Best place to HIDE: where she shoots least
    best_hide  = her_shoot_pct.index(min(her_shoot_pct)) + 1

    # Top combos she uses
    top_combos = sorted(combo_counts.items(), key=lambda x: x[1], reverse=True)[:3]
    top_combos_fmt = [
        {'hide': k[0], 'shoot': k[1], 'count': v, 'pct': round(v/total*100)}
        for k, v in top_combos
    ]

    # Hit rates
    hit_rate_you = round(you_scored_total / total * 100) if total > 0 else 0
    hit_rate_her = round(she_scored_total / total * 100) if total > 0 else 0

    # Sequential pattern: what did she do last round?
    last_her_hide  = rows[-1]['her_hide']  if rows else None
    last_her_shoot = rows[-1]['her_shoot'] if rows else None

    # After last_her_hide X, where does she tend to hide next?
    next_hide_given_last = [0, 0, 0]
    for i in range(1, len(rows)):
        if rows[i-1]['her_hide'] == last_her_hide:
            next_hide_given_last[rows[i]['her_hide'] - 1] += 1
    seq_total = sum(next_hide_given_last)
    seq_hide_pct = [round(c / seq_total * 100) if seq_total > 0 else 0 for c in next_hide_given_last]

    return {
        'total_rounds':    total,
        'her_hide_pct':    her_hide_pct,
        'her_shoot_pct':   her_shoot_pct,
        'your_hide_pct':   [round(c/total*100) for c in your_hide_counts],
        'your_shoot_pct':  [round(c/total*100) for c in your_shoot_counts],
        'best_shoot':      best_shoot,
        'best_hide':       best_hide,
        'top_combos':      top_combos_fmt,
        'hit_rate_you':    hit_rate_you,
        'hit_rate_her':    hit_rate_her,
        'last_her_hide':   last_her_hide,
        'last_her_shoot':  last_her_shoot,
        'seq_hide_pct':    seq_hide_pct,
    }

# ── Routes ────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/stats')
def stats():
    return jsonify(compute_stats())

@app.route('/api/games/active')
def active_game():
    with get_db() as db:
        game = db.execute(
            "SELECT * FROM games WHERE winner IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not game:
            return jsonify(None)
        rounds = db.execute(
            "SELECT * FROM rounds WHERE game_id=? ORDER BY round_num",
            (game['id'],)
        ).fetchall()
    return jsonify({
        'id':        game['id'],
        'your_hits': game['your_hits'],
        'her_hits':  game['her_hits'],
        'rounds':    [dict(r) for r in rounds],
    })

@app.route('/api/games/new', methods=['POST'])
def new_game():
    with get_db() as db:
        # Close any open game
        db.execute("UPDATE games SET winner='abandoned' WHERE winner IS NULL")
        cur = db.execute("INSERT INTO games DEFAULT VALUES")
        game_id = cur.lastrowid
    return jsonify({'game_id': game_id})

@app.route('/api/rounds', methods=['POST'])
def add_round():
    data       = request.json
    game_id    = data['game_id']
    your_hide  = int(data['your_hide'])
    your_shoot = int(data['your_shoot'])
    her_hide   = int(data['her_hide'])
    her_shoot  = int(data['her_shoot'])

    you_scored = 1 if your_shoot == her_hide  else 0
    she_scored = 1 if her_shoot  == your_hide else 0

    with get_db() as db:
        game = db.execute("SELECT * FROM games WHERE id=?", (game_id,)).fetchone()
        if not game:
            return jsonify({'error': 'Game not found'}), 404

        round_num  = game['rounds'] + 1
        new_your   = game['your_hits'] + you_scored
        new_her    = game['her_hits']  + she_scored

        db.execute(
            "INSERT INTO rounds (game_id,round_num,your_hide,your_shoot,her_hide,her_shoot,you_scored,she_scored) VALUES (?,?,?,?,?,?,?,?)",
            (game_id, round_num, your_hide, your_shoot, her_hide, her_shoot, you_scored, she_scored)
        )

        winner = None
        if new_your >= 3:
            winner = 'you'
        elif new_her >= 3:
            winner = 'her'

        db.execute(
            "UPDATE games SET your_hits=?, her_hits=?, rounds=?, winner=? WHERE id=?",
            (new_your, new_her, round_num, winner, game_id)
        )

    return jsonify({
        'you_scored':  you_scored,
        'she_scored':  she_scored,
        'your_hits':   new_your,
        'her_hits':    new_her,
        'round_num':   round_num,
        'winner':      winner,
    })

@app.route('/api/games/history')
def game_history():
    with get_db() as db:
        games = db.execute(
            "SELECT * FROM games WHERE winner IS NOT NULL AND winner != 'abandoned' ORDER BY id DESC LIMIT 20"
        ).fetchall()
    return jsonify([dict(g) for g in games])

@app.route('/api/rounds/last', methods=['DELETE'])
def delete_last_round():
    """Undo the last round of the active game."""
    with get_db() as db:
        game = db.execute("SELECT * FROM games WHERE winner IS NULL ORDER BY id DESC LIMIT 1").fetchone()
        if not game:
            return jsonify({'error': 'No active game'}), 404
        last = db.execute(
            "SELECT * FROM rounds WHERE game_id=? ORDER BY round_num DESC LIMIT 1",
            (game['id'],)
        ).fetchone()
        if not last:
            return jsonify({'error': 'No rounds to undo'}), 404
        db.execute("DELETE FROM rounds WHERE id=?", (last['id'],))
        db.execute(
            "UPDATE games SET your_hits=your_hits-?, her_hits=her_hits-?, rounds=rounds-1, winner=NULL WHERE id=?",
            (last['you_scored'], last['she_scored'], game['id'])
        )
    return jsonify({'ok': True})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5007, debug=False)
