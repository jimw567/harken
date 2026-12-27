"""Private shared color slots keyed by the final displayed project badge.

Resolve the display label once, then use that exact label as color identity.
No filesystem resolution, repository lookup, network or authorization here.
"""
import contextlib
import re
import sqlite3


# Bright small-text accents on #303037; first eight retain original slot colors.
PALETTE = ('#ccbb44', '#ff44ff', '#00ffff', '#00aaaa',
           '#77ff00', '#ffffaa', '#ddaaff', '#ff6677',
           '#66aa00', '#11dd99', '#4499ff', '#ee77cc',
           '#aaeeaa', '#77cccc', '#ff7700', '#aadd11')
MAX_PROJECTS = 8192


def project_key(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or not value.isprintable():
        return None
    try:
        if len(value.encode('utf-8')) > 4096:
            return None
    except UnicodeError:
        return None
    return value.rstrip('/') or '/'


def badge_label(project):
    """The existing basename/word resolution, shared by label and allocation.

    Word separators are the UI's ASCII non-alphanumeric boundaries. Preserve
    the old first-two-character fallback for one-word and non-ASCII basenames.
    """
    key = project_key(project)
    if key is None:
        return None
    name = key.split('/')[-1] or key
    words = [word for word in re.split(r'[^a-zA-Z0-9]+', name) if word]
    label = (words[0][0] + words[1][0] if len(words) > 1 else name[:2]).upper()
    return label if label and len(label) <= 6 and label.isprintable() else None


class Store:
    def __init__(self, journal):
        self.journal = journal
        try:
            with self._transaction() as db:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_badge_colors'").fetchone()
                if exists is None:
                    db.execute('CREATE TABLE project_badge_colors ('
                               'badge TEXT PRIMARY KEY, slot INTEGER NOT NULL UNIQUE '
                               'CHECK (slot >= 0 AND slot < 16))')
                    # Keep the legacy path table intact. If multiple old paths
                    # resolve to one label, the lowest original slot wins once.
                    legacy = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_colors'").fetchone()
                    if legacy:
                        rows = db.execute('SELECT project,slot FROM project_colors ORDER BY slot LIMIT ?', (MAX_PROJECTS + 1,)).fetchall()
                        if len(rows) > MAX_PROJECTS:
                            raise OSError('Private project color storage is unavailable')
                        used, labels = set(), set()
                        for row in rows:
                            label, slot = badge_label(row['project']), row['slot']
                            if label is None or type(slot) is not int or not 0 <= slot < len(PALETTE) or slot in used:
                                raise OSError('Private project color storage is unavailable')
                            used.add(slot)
                            if label not in labels:
                                db.execute('INSERT INTO project_badge_colors VALUES (?,?)', (label, slot))
                                labels.add(label)
        except OSError:
            pass  # Optional display metadata cannot prevent server startup.

    @contextlib.contextmanager
    def _transaction(self):
        try:
            with self.journal.lock, contextlib.closing(self.journal.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                yield db
        except (OSError, sqlite3.Error):
            raise OSError('Private project color storage is unavailable') from None

    def decorate(self, agents):
        """Return copies with one persistent slot per final displayed badge key.

        New labels are sorted before allocation; existing labels never repaint.
        Filters, servers and absent projects cannot recycle their reserved slots.
        """
        if not isinstance(agents, (list, tuple)) or len(agents) > 1024:
            raise ValueError('Expected at most 1024 authorized agents')
        copies = [dict(agent) for agent in agents]
        for agent in copies:
            agent.pop('project_color', None)
            agent.pop('project_color_state', None)
            agent['project_badge'] = badge_label(agent.get('project'))
        keys = {agent['project_badge'] for agent in copies if agent['project_badge'] is not None}
        try:
            with self._transaction() as db:
                rows = db.execute('SELECT badge,slot FROM project_badge_colors LIMIT 17').fetchall()
                if len(rows) > len(PALETTE):
                    raise OSError('Private project color storage is unavailable')
                slots = {}
                for row in rows:
                    key, slot = row['badge'], row['slot']
                    if (not isinstance(key, str) or not key or len(key) > 6 or not key.isprintable()
                            or type(slot) is not int or not 0 <= slot < len(PALETTE) or slot in slots.values()):
                        raise OSError('Private project color storage is unavailable')
                    slots[key] = slot
                free = [slot for slot in range(len(PALETTE)) if slot not in slots.values()]
                for key in sorted(keys - slots.keys()):
                    if not free:
                        break
                    slot = free.pop(0)
                    db.execute('INSERT INTO project_badge_colors (badge,slot) VALUES (?,?)', (key, slot))
                    slots[key] = slot
            for agent in copies:
                key = agent['project_badge']
                if key in slots:
                    agent.update(project_color=PALETTE[slots[key]], project_color_state='assigned')
                else:
                    agent['project_color_state'] = 'capacity' if key is not None else 'unavailable'
        except OSError:
            for agent in copies:
                agent.pop('project_color', None)
                agent['project_color_state'] = 'unavailable'
        return copies
