"""Bounded read-only M7 detection. Never answers, dials, records, or sends."""
import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import time
from .audio_bridge import AudioBridge
from .bridge import NotificationBridge
from .calls import APPS, CallInbox, CallPolicy
from .config import Config
from .events import EventHub
from .phone import PhoneController
from .safety import Blocked, DeviceLock
from .store import LifeStore, write_json


def status(config):
    policy = CallPolicy(config).read()
    return {**AudioBridge().status(), 'detect_incoming': policy['detect_incoming'],
            'auto_answer_configured': policy['auto_answer'],
            'configured_contact_count': sum(map(len, policy['allowed_contacts'].values())),
            'max_call_seconds': policy['max_call_seconds'], 'max_silence_seconds': policy['max_silence_seconds'],
            'max_turns': policy['max_turns'], 'allow_outgoing_calls': False, 'save_raw_call_audio': False}


async def listen(config, directory, minutes=5, app='com.tencent.mm'):
    if type(minutes) not in (int, float) or not 0 < minutes <= 10:raise ValueError('CALL_WINDOW_LIMIT')
    if app not in APPS:raise ValueError('CALL_APP_INVALID')
    if not CallPolicy(config).read()['detect_incoming']:raise Blocked('CALL_DETECTION_DISABLED')
    config = replace(config, notification_packages=(app,))
    directory = Path(directory).resolve()
    with DeviceLock(config.serial) as lock:
        directory.mkdir(parents=True, exist_ok=False)
        store = LifeStore(config.data, str(directory), config.serial, 'live_read_only_call_detection')
        phone = PhoneController(config, directory / 'unused-screens')
        bridge = None
        started = time.time(); deadline = time.monotonic() + minutes * 60
        reason = 'CALL_WINDOW_INTERRUPTED'
        observed = []
        try:
            bridge = NotificationBridge(config, phone)
            await bridge.connect(max(1, min(600, minutes * 60)))
            inbox = CallInbox(store); hub = EventHub(store, (app,))
            store.update(status='running', deadline=started + minutes * 60,
                         pending_path=str(lock.pending), emergency_path=str(lock.emergency))
            write_json(directory / 'WINDOW_READY.json', {'opened_at': started, 'deadline': started + minutes * 60,
                'source_app': app, 'ui_inputs_allowed': False, 'auto_answer_available': False,
                'audio_capture_started': False, 'purpose': 'real_incoming_call_detection_only'})
            reason = 'GLOBAL_DEADLINE'
            while time.monotonic() < deadline:
                if (directory / 'STOP').exists() or lock.emergency.exists():
                    reason = 'STOP_REQUESTED'; break
                await bridge.poll(hub)
                inbox.expire_ringing()
                # Match device-reported post time too: retained old notifications are not a fresh call.
                observed = [call for call in inbox.recent(started) if store.db.execute(
                    'SELECT posted>=? FROM voice_sessions WHERE id=?', (started, call['call_id'])).fetchone()[0]]
                if observed:
                    write_json(directory / 'CALL_DETECTION.json', {'calls': observed, 'scope': 'actual_notification_metadata_only',
                        'caller_identity_verified': False, 'calls_answered': 0, 'audio_capture_started': False,
                        'two_way_conversation_verified': False})
                    reason = 'CALL_METADATA_UNRECOGNIZED' if all(c['state'] == 'identity_unknown' for c in observed) else 'CALL_NOTIFICATION_OBSERVED'
                    break
                store.update()
                await asyncio.sleep(min(.5, max(0, deadline - time.monotonic())))
        except BaseException as error:
            reason = str(error)[:120] or type(error).__name__
            raise
        finally:
            inactive = False
            try:
                inactive = await bridge.close() if bridge else True
            finally:
                try:
                    write_json(directory / 'CALL_WINDOW_RESULT.json', {'reason': reason, 'notifications_observed': len(observed),
                        'calls_answered': 0, 'messages_sent': 0, 'audio_capture_started': False,
                        'notification_collection_inactive': inactive, 'two_way_conversation_verified': False})
                    store.finish('completed' if reason == 'CALL_NOTIFICATION_OBSERVED' else 'stopped', reason)
                finally:store.close()
        return {'reason': reason, 'session': str(directory), 'calls_answered': 0}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('status', 'listen'))
    parser.add_argument('--profile', default='find-x6')
    parser.add_argument('--session')
    parser.add_argument('--minutes', type=float, default=5)
    parser.add_argument('--app', choices=('wechat', 'qq'), default='wechat')
    args = parser.parse_args(argv)
    config = Config.load(args.profile)
    if args.command == 'status':result = status(config)
    else:
        if not args.session:parser.error('listen requires a new --session')
        result = asyncio.run(listen(config, args.session, args.minutes,
            'com.tencent.mm' if args.app == 'wechat' else 'com.tencent.mobileqq'))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if args.command == 'status' or result['reason'] == 'CALL_NOTIFICATION_OBSERVED' else 2


if __name__ == '__main__':raise SystemExit(main())
