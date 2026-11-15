"""M7 call discovery and durable lifecycle. This module never operates call UI."""
import hashlib
import json
import math
import re
import time
from .safety import Blocked

APPS = {'com.tencent.mm', 'com.tencent.mobileqq'}
TERMINAL = {'ended', 'declined', 'missed', 'dropped', 'unknown', 'audio_unavailable'}
TRANSITIONS = {
    'identity_unknown': {'missed', 'ended', 'unknown'},
    'detected': {'scoped', 'missed', 'ended', 'audio_unavailable', 'unknown'},
    'scoped': {'answering', 'declined', 'missed', 'ended', 'audio_unavailable', 'unknown'},
    'answering': {'connected_audio_unverified', 'missed', 'dropped', 'unknown'},
    'connected_audio_unverified': {'conversing', 'ending', 'dropped', 'audio_unavailable', 'unknown'},
    'conversing': {'ending', 'dropped', 'audio_unavailable', 'unknown'},
    'ending': {'ended', 'dropped', 'unknown'},
}
INVITE = re.compile(r'邀请你(?:进行)?(?:语音|视频)通话|(?:语音|视频)通话邀请|来电|incoming (?:voice |video )?call', re.I)
MEDIA = re.compile(r'语音|视频|voice|video', re.I)


def classify_notification(raw):
    """Only OS call metadata plus call wording; a chat about calls is not a call."""
    if raw.get('package') not in APPS or raw.get('category') not in {'call', 'missed_call'}:
        return None
    title, text = raw.get('title', ''), raw.get('text', '')
    if not isinstance(title, str) or not isinstance(text, str):return None
    content = title[:100] + ' ' + text[:300]
    media = 'video' if re.search(r'视频|video', content, re.I) else 'voice' if re.search(r'语音|voice', content, re.I) else 'unknown'
    if raw.get('category') == 'missed_call' or re.search(r'未接|未应答|missed call', content, re.I):phase = 'missed'
    elif re.search(r'通话已结束|通话结束|已挂断|call ended', content, re.I):phase = 'ended'
    elif INVITE.search(content):phase = 'detected'
    elif re.search(r'通话中|正在通话|ongoing call', content, re.I):phase = 'connected_audio_unverified'
    else:
        actions = raw.get('action_titles', [])
        if not isinstance(actions, list) or len(actions) > 8 or any(not isinstance(a, str) for a in actions):return None
        labels = {a.strip().lower() for a in actions}
        phase = 'detected' if (MEDIA.search(content) and labels & {'接听', '接听电话', 'answer', 'accept'}
                and labels & {'拒绝', '挂断', 'decline', 'reject'}) else 'identity_unknown'
    return {'phase': phase, 'media': media, 'recognition': 'os_category_and_visible_call_labels',
            'identity_complete': False, 'account_ref': None, 'peer_ref': None}


def initialize(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS voice_sessions(
      id TEXT PRIMARY KEY,device TEXT NOT NULL,session TEXT NOT NULL,event_id TEXT NOT NULL,
      source_app TEXT NOT NULL,source_key TEXT NOT NULL,posted REAL NOT NULL,created REAL NOT NULL,
      updated REAL NOT NULL,state TEXT NOT NULL,media TEXT NOT NULL,body TEXT NOT NULL,
      UNIQUE(device,event_id));
    CREATE INDEX IF NOT EXISTS calls_recent ON voice_sessions(device,created);
    ''')


class CallPolicy:
    """Independent call settings; existing message permissions do not enable calls."""
    def __init__(self, config):self.config = config

    def read(self):
        path = self.config.data / 'calls.private.json'
        if not path.exists():
            return {'detect_incoming': True, 'auto_answer': False, 'accounts': {}, 'allowed_contacts': {},
                    'max_call_seconds': 300, 'max_silence_seconds': 30, 'max_turns': 6}
        try:
            if path.stat().st_size > 16384:raise ValueError()
            value = json.loads(path.read_text(encoding='utf8'))
            if not isinstance(value, dict) or value.get('version') != 1 or value.get('serial') != self.config.serial:raise ValueError()
            for flag, default in [('detect_incoming', True), ('auto_answer', False)]:
                if type(value.get(flag, default)) is not bool:raise ValueError()
                value.setdefault(flag, default)
            if value.get('allow_outgoing_calls', False) is not False or value.get('save_raw_call_audio', False) is not False:raise ValueError()
            for key in ('accounts', 'allowed_contacts'):
                if not isinstance(value.get(key, {}), dict):raise ValueError()
                value.setdefault(key, {})
            if any(app not in APPS or not isinstance(account, str) or not account for app, account in value['accounts'].items()):raise ValueError()
            if any(app not in APPS or not isinstance(peers, list) or len(peers) > 100
                   or any(not isinstance(p, str) or not p or p == '*' for p in peers)
                   for app, peers in value['allowed_contacts'].items()):raise ValueError()
            for key, default, maximum in [('max_call_seconds', 300, 600), ('max_silence_seconds', 30, 60), ('max_turns', 6, 20)]:
                number = value.get(key, default)
                if type(number) is not int or not 1 <= number <= maximum:raise ValueError()
                value[key] = number
            return value
        except (ValueError, TypeError, OSError):raise Blocked('CALL_POLICY_INVALID') from None

    def check_answer(self, binding, media, bridge):
        value = self.read()
        binding.validate()
        if media != 'voice' or binding.kind != 'dm':raise Blocked('ONLY_PRIVATE_VOICE_CALL_SUPPORTED')
        if not value['auto_answer']:raise Blocked('CALL_AUTO_ANSWER_DISABLED')
        if (value['accounts'].get(binding.app) != binding.account
                or binding.peer not in value['allowed_contacts'].get(binding.app, [])):
            raise Blocked('CALL_TARGET_NOT_ALLOWED')
        # An endpoint inventory or M6 native-message proof cannot enable answering.
        if not bridge.answer_available(binding.app, binding.account):raise Blocked('CALL_DUPLEX_AUDIO_UNVERIFIED')
        return value


class CallInbox:
    def __init__(self, store):
        self.store, self.db = store, store.db
        initialize(self.db)

    def ingest(self, raw, event_id):
        detected = classify_notification(raw)
        if not detected:return None
        now = time.time()
        body = {**detected, 'call_answered': False, 'downlink_verified': False, 'uplink_verified': False,
                'two_way_conversation_verified': False, 'turns': 0, 'ai_announced': False,
                'source_type': self.store.state.get('run_kind', 'unclassified')}
        call_id = hashlib.sha256((self.store.serial + '|' + event_id).encode()).hexdigest()
        cursor = self.db.execute('INSERT OR IGNORE INTO voice_sessions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
            (call_id, self.store.serial, self.store.session, event_id, raw['package'], raw['event_key'],
             raw['posted_at'], now, now, detected['phase'], detected['media'], json.dumps(body)))
        # A call notification must not enter the normal text/voice-message reply pipeline.
        self.db.execute("UPDATE inbound_events SET status='classified',decision='read_only',note='M7_CALL_EVENT' WHERE id=? AND device=?",
                        (event_id, self.store.serial))
        self.db.commit()
        if cursor.rowcount:
            self.store.event('incoming_call_detected' if detected['phase'] == 'detected' else 'call_notification_observed',
                {'call_id': call_id, 'event_id': event_id, 'source_app': raw['package'], **body,
                 'outbound_dispatched': False})
        return call_id

    def get(self, call_id):
        row = self.db.execute('SELECT state,source_app,media,body FROM voice_sessions WHERE id=? AND device=?',
                              (call_id, self.store.serial)).fetchone()
        if not row:raise Blocked('CALL_NOT_FOUND')
        return {'call_id': call_id, 'state': row[0], 'source_app': row[1], 'media': row[2], **json.loads(row[3])}

    def transition(self, call_id, state, reason, **evidence):
        """Record adapter observations, never issue UI/audio operations or replay a call."""
        current = self.get(call_id)
        if state not in TRANSITIONS.get(current['state'], set()):raise Blocked('CALL_STATE_TRANSITION_INVALID')
        body = {k: v for k, v in current.items() if k not in {'call_id', 'state', 'source_app', 'media'}}
        if state == 'answering':
            if evidence.get('answer_authorized') is not True or evidence.get('duplex_preflight_verified') is not True:
                raise Blocked('CALL_ANSWER_PREFLIGHT_REQUIRED')
            body['answer_attempted_at'] = time.time()
        if state == 'connected_audio_unverified':body['call_answered'] = True
        if state == 'conversing':
            if any(evidence.get(k) is not True for k in ('downlink_verified', 'uplink_verified', 'ai_announced')):
                raise Blocked('CALL_AUDIO_AND_AI_ANNOUNCEMENT_REQUIRED')
            body.update(downlink_verified=True, uplink_verified=True, ai_announced=True)
        # Explicitly copy only supported proof flags. Call transcripts/raw audio never enter this ledger.
        if state == 'ended':
            turns = evidence.get('verified_turns', 0)
            if type(turns) is not int or not 0 <= turns <= 20:raise Blocked('CALL_TURNS_INVALID')
            body['turns'] = turns
            body['resources_released'] = evidence.get('resources_released') is True
            body['two_way_conversation_verified'] = bool(turns >= 3 and body['downlink_verified']
                and body['uplink_verified'] and body['ai_announced'] and body['resources_released'])
        body['reason'] = str(reason)[:120]
        updated = time.time()
        cursor = self.db.execute('UPDATE voice_sessions SET state=?,body=?,updated=? WHERE id=? AND device=? AND state=?',
            (state, json.dumps(body), updated, call_id, self.store.serial, current['state']))
        self.db.commit()
        if not cursor.rowcount:raise Blocked('CALL_STATE_CHANGED')
        self.store.event('call_state_changed', {'call_id': call_id, 'before': current['state'], 'state': state,
                        'reason': body['reason'], 'two_way_conversation_verified': body['two_way_conversation_verified']})
        return self.get(call_id)

    def expire_ringing(self, max_age=60):
        if type(max_age) is not int or not 1 <= max_age <= 120:raise ValueError('CALL_RING_TIMEOUT_INVALID')
        rows = self.db.execute("SELECT id FROM voice_sessions WHERE device=? AND state IN ('detected','scoped') AND created<?",
                               (self.store.serial, time.time() - max_age)).fetchall()
        for (call_id,) in rows:self.transition(call_id, 'missed', 'RING_TIMEOUT_NO_ANSWER')
        return len(rows)

    def recent(self, since):
        if type(since) not in (int, float) or not math.isfinite(since):raise ValueError('CALL_TIME_INVALID')
        return [self.get(row[0]) for row in self.db.execute(
            'SELECT id FROM voice_sessions WHERE device=? AND created>=? ORDER BY created LIMIT 100', (self.store.serial, since))]
