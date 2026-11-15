"""Offline call-state and notification regressions; no real call is made."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch
from digitallife_v2.audio_bridge import AudioBridge, assess_devices
from digitallife_v2.call_cli import listen, status
from digitallife_v2.calls import CallInbox, CallPolicy, classify_notification
from digitallife_v2.events import EventHub
from digitallife_v2.safety import Blocked, DeviceLock
from digitallife_v2.phone import PhoneController
from digitallife_v2.social import Binding
from digitallife_v2.store import LifeStore
from test_m1 import config

WX = 'com.tencent.mm'


class CallsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.cfg = config(self.root)
        self.directory = self.root / 'session'; self.directory.mkdir()
        self.store = LifeStore(self.cfg.data, str(self.directory), self.cfg.serial, 'fixture')
        self.addCleanup(self.store.close)
        self.hub = EventHub(self.store, (WX,)); self.inbox = CallInbox(self.store)

    def raw(self, **changes):
        return {'package': WX, 'event_key': 'fixture-incoming', 'posted_at': time.time(),
                'title': 'Fixture caller', 'text': '邀请你语音通话', 'category': 'call',
                'ongoing': True, 'action_titles': ['接听', '拒绝'], **changes}

    def detect(self, **changes):
        eid = self.hub.ingest(self.raw(**changes))
        return self.store.db.execute('SELECT id FROM voice_sessions WHERE event_id=?', (eid,)).fetchone()[0]

    def policy(self, **changes):
        value = {'version': 1, 'serial': self.cfg.serial, 'auto_answer': True,
                 'accounts': {WX: 'fixture_account'}, 'allowed_contacts': {WX: ['fixture_peer']}, **changes}
        (self.cfg.data / 'calls.private.json').write_text(json.dumps(value), encoding='utf8')

    def binding(self):
        return Binding(WX, 'fixture_account', 'fixture_peer', 'dm', True, ('actual-page',), time.time(), 'fixture')

    def test_ongoing_call_is_discovered_without_reply_or_guessed_identity(self):
        call = self.inbox.get(self.detect())
        self.assertEqual(call['state'], 'detected'); self.assertFalse(call['identity_complete'])
        self.assertIsNone(call['peer_ref']); self.assertIsNone(self.hub.next())
        self.assertFalse(call['call_answered']); self.assertFalse(call['two_way_conversation_verified'])
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM social_outbox').fetchone()[0], 0)
        self.assertEqual(self.store.state['requests'], 0)
        log = (self.directory / 'events.jsonl').read_text(encoding='utf8')
        self.assertNotIn('Fixture caller', log)

    def test_message_about_calls_is_not_promoted(self):
        for category in ('msg', '', None):
            self.assertIsNone(classify_notification(self.raw(category=category)))
        self.hub.ingest(self.raw(category='msg'))
        self.assertIsNotNone(self.hub.next())
        self.assertEqual(self.inbox.recent(0), [])

    def test_unknown_app_or_unlisted_source_cannot_create_call(self):
        self.assertIsNone(classify_notification(self.raw(package='untrusted.app')))
        self.assertIsNone(self.hub.ingest(self.raw(package='com.tencent.mobileqq')))
        self.assertEqual(self.inbox.recent(0), [])

    def test_duplicate_callback_and_snapshot_remain_one_call_across_restart(self):
        raw = self.raw(); eid = self.hub.ingest(raw)
        self.assertIsNone(self.hub.ingest({**raw, 'source_kind': 'active_snapshot'}))
        self.assertEqual(len(CallInbox(self.store).recent(0)), 1)
        call_id = self.inbox.recent(0)[0]['call_id']
        self.inbox.transition(call_id, 'missed', 'NO_ANSWER')
        self.hub.ingest(raw)
        self.assertEqual(self.inbox.get(call_id)['state'], 'missed')
        self.assertEqual(self.store.db.execute('SELECT event_id FROM voice_sessions').fetchone()[0], eid)

    def test_connected_notification_is_not_audio_proof(self):
        call = self.inbox.get(self.detect(text='语音通话中'))
        self.assertEqual(call['state'], 'connected_audio_unverified')
        self.assertFalse(call['call_answered']); self.assertFalse(call['uplink_verified'])

    def test_video_and_unknown_media_remain_explicit(self):
        self.assertEqual(classify_notification(self.raw(text='邀请你视频通话'))['media'], 'video')
        self.assertEqual(classify_notification(self.raw(text='来电'))['media'], 'unknown')
        self.assertEqual(classify_notification(self.raw(category='missed_call', text='未接来电'))['phase'], 'missed')

    def test_call_actions_require_voice_label_and_both_buttons(self):
        self.assertEqual(classify_notification(self.raw(text='语音通话'))['phase'], 'detected')
        self.assertEqual(classify_notification(self.raw(text='普通消息'))['phase'], 'identity_unknown')
        self.assertEqual(classify_notification(self.raw(text='语音通话', action_titles=['接听']))['phase'], 'identity_unknown')
        self.assertIsNone(classify_notification(self.raw(text='语音通话', action_titles='接听')))

    def test_unknown_call_metadata_cannot_enter_normal_auto_reply(self):
        call_id = self.detect(text='Unrecognized call content', action_titles=[])
        self.assertEqual(self.inbox.get(call_id)['state'], 'identity_unknown')
        self.assertIsNone(self.hub.next())

    def test_ringing_expires_without_answering(self):
        call_id = self.detect()
        self.store.db.execute('UPDATE voice_sessions SET created=?', (time.time() - 61,)); self.store.db.commit()
        self.assertEqual(self.inbox.expire_ringing(), 1)
        self.assertEqual(self.inbox.get(call_id)['state'], 'missed')
        self.assertFalse(self.inbox.get(call_id)['call_answered'])
        self.assertEqual(self.inbox.expire_ringing(), 0)

    def test_messages_do_not_grant_call_permissions(self):
        self.assertFalse(CallPolicy(self.cfg).read()['auto_answer'])
        with self.assertRaisesRegex(Blocked, 'AUTO_ANSWER_DISABLED'):
            CallPolicy(self.cfg).check_answer(self.binding(), 'voice', AudioBridge())

    def test_specific_contact_and_independent_duplex_gate(self):
        self.policy(allowed_contacts={WX: ['somebody_else']})
        with self.assertRaisesRegex(Blocked, 'TARGET_NOT_ALLOWED'):
            CallPolicy(self.cfg).check_answer(self.binding(), 'voice', AudioBridge())
        self.policy()
        with self.assertRaisesRegex(Blocked, 'DUPLEX_AUDIO_UNVERIFIED'):
            CallPolicy(self.cfg).check_answer(self.binding(), 'voice', AudioBridge())
        self.assertFalse(status(self.cfg)['auto_answer_available'])

    def test_bad_configuration_cannot_enable_calls_or_recording(self):
        for changes in ({'auto_answer': 'true'}, {'max_call_seconds': 601}, {'max_turns': True},
                        {'save_raw_call_audio': True}, {'allow_outgoing_calls': True},
                        {'allowed_contacts': {WX: ['*']}}, {'serial': 'ANOTHER_DEVICE'}):
            with self.subTest(changes=changes):
                self.policy(**changes)
                with self.assertRaisesRegex(Blocked, 'CALL_POLICY_INVALID'):CallPolicy(self.cfg).read()

    def test_video_and_group_cannot_use_private_voice_call_scope(self):
        self.policy()
        with self.assertRaisesRegex(Blocked, 'ONLY_PRIVATE_VOICE_CALL'):
            CallPolicy(self.cfg).check_answer(self.binding(), 'video', AudioBridge())

    def test_answer_or_state_change_does_not_imply_conversation_pass(self):
        call_id = self.detect(); self.inbox.transition(call_id, 'scoped', 'ACTUAL_PEER_BOUND')
        with self.assertRaisesRegex(Blocked, 'PREFLIGHT'):self.inbox.transition(call_id, 'answering', 'MODEL_INTENT_ONLY')
        self.inbox.transition(call_id, 'answering', 'FIXTURE', answer_authorized=True, duplex_preflight_verified=True)
        call = self.inbox.transition(call_id, 'connected_audio_unverified', 'ACTUAL_CONNECTED_UI')
        self.assertTrue(call['call_answered']); self.assertFalse(call['two_way_conversation_verified'])
        with self.assertRaisesRegex(Blocked, 'AUDIO_AND_AI'):self.inbox.transition(call_id, 'conversing', 'UI_ONLY')
        self.inbox.transition(call_id, 'ending', 'TIMEOUT')
        call = self.inbox.transition(call_id, 'ended', 'RELEASED', verified_turns=3, resources_released=True)
        self.assertFalse(call['two_way_conversation_verified'])

    def test_three_turns_and_release_are_independent_requirements(self):
        for turns, released, expected in ((2, True, False), (3, False, False), (3, True, True)):
            call_id = self.detect(event_key=f'{turns}-{released}')
            self.inbox.transition(call_id, 'scoped', 'FIXTURE')
            self.inbox.transition(call_id, 'answering', 'FIXTURE', answer_authorized=True, duplex_preflight_verified=True)
            self.inbox.transition(call_id, 'connected_audio_unverified', 'FIXTURE')
            self.inbox.transition(call_id, 'conversing', 'FIXTURE', downlink_verified=True, uplink_verified=True, ai_announced=True)
            self.inbox.transition(call_id, 'ending', 'FIXTURE')
            call = self.inbox.transition(call_id, 'ended', 'FIXTURE', verified_turns=turns, resources_released=released)
            self.assertEqual(call['two_way_conversation_verified'], expected)
            self.assertEqual(call['source_type'], 'fixture')
            with self.assertRaisesRegex(Blocked, 'TRANSITION_INVALID'):self.inbox.transition(call_id, 'answering', 'NO_REDIAL')


class AudioRouteTests(unittest.TestCase):
    def pair(self, name):
        return [{'name': f'{name} {side} (VB-Audio Virtual Cable)', 'hostapi': 0,
                 'max_input_channels': 2 if side == 'Output' else 0,
                 'max_output_channels': 2 if side == 'Input' else 0, 'default_samplerate': 48000}
                for side in ('Input', 'Output')]

    def assess(self, devices):return assess_devices(devices, [{'name': 'Windows WASAPI'}])

    def test_single_m6_cable_is_not_a_duplex_call_route(self):
        result = self.assess(self.pair('CABLE'))
        self.assertEqual(result['isolated_virtual_pairs'], ['CABLE'])
        self.assertFalse(result['separate_cable_route_candidate'])
        self.assertFalse(result['auto_answer_available']); self.assertFalse(result['capture_started'])

    def test_two_cables_are_candidates_not_verified_audio(self):
        result = self.assess(self.pair('CABLE') + self.pair('CABLE-A'))
        self.assertTrue(result['separate_cable_route_candidate'])
        self.assertFalse(result['uplink_verified']); self.assertFalse(result['downlink_verified'])

    def test_ambiguous_endpoints_and_other_api_cannot_enable_candidate(self):
        result = self.assess(self.pair('CABLE') + self.pair('CABLE-A') * 2)
        self.assertFalse(result['separate_cable_route_candidate'])
        result = assess_devices(self.pair('CABLE'), [{'name': 'Windows MME'}])
        self.assertEqual(result['isolated_virtual_pairs'], [])


class CallListenTests(unittest.IsolatedAsyncioTestCase):
    async def test_remote_transport_checks_hardware_serial_and_full_identity(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        cfg = replace(config(Path(folder.name)), adb_target='100.103.11.90:45678')
        phone = PhoneController(cfg, Path(folder.name) / 'screens')
        async def text(*args):
            if args == ('get-state',):return 'device'
            if args[-1] == 'ro.serialno':return cfg.serial
            return cfg.identity[args[-1]]
        phone._text = AsyncMock(side_effect=text)
        self.assertEqual(await phone.identity(), cfg.identity)
        phone._text = AsyncMock(side_effect=['device', 'ANOTHER_DEVICE'])
        with self.assertRaisesRegex(Blocked, 'DEVICE_SERIAL_CHANGED'):await phone.identity()
        phone._text.assert_awaited_with('shell', 'getprop', 'ro.serialno')

    async def test_invalid_remote_target_cannot_be_an_adb_option_or_hostname(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        cfg = config(Path(folder.name))
        for target in ('-e', 'example.com:5555', '100.103.11.90:0', '100.103.11.90:65536', '100.103.11.90:5555;id'):
            with self.subTest(target=target):
                with self.assertRaisesRegex(ValueError, 'ADB_TARGET_IPV4_PORT_REQUIRED'):replace(cfg, adb_target=target)

    async def test_fresh_call_detection_finishes_without_phone_input_or_audio(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        root = Path(folder.name); cfg = config(root); directory = root / 'window'
        async def poll(hub):
            hub.ingest({'package': WX, 'event_key': 'fresh', 'posted_at': time.time(),
                        'category': 'call', 'title': 'Caller', 'text': '邀请你语音通话'})
        bridge = AsyncMock(); bridge.poll.side_effect = poll; bridge.close.return_value = True
        original = DeviceLock.__init__
        def init(lock, serial):original(lock, serial); lock.root = root / 'locks'
        with patch.object(DeviceLock, '__init__', init), patch('digitallife_v2.call_cli.NotificationBridge', return_value=bridge):
            result = await listen(cfg, directory, minutes=.1)
        self.assertEqual(result['reason'], 'CALL_NOTIFICATION_OBSERVED')
        output = json.loads((directory / 'CALL_DETECTION.json').read_text(encoding='utf8'))
        self.assertEqual(output['calls_answered'], 0); self.assertFalse(output['caller_identity_verified'])
        bridge.close.assert_awaited_once()

    async def test_missing_bridge_configuration_records_failure_and_closes_store(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        root = Path(folder.name); cfg = config(root); directory = root / 'window'
        original = DeviceLock.__init__
        def init(lock, serial):original(lock, serial); lock.root = root / 'locks'
        with patch.object(DeviceLock, '__init__', init):
            with self.assertRaises(FileNotFoundError):await listen(cfg, directory, minutes=.1)
        result = json.loads((directory / 'CALL_WINDOW_RESULT.json').read_text(encoding='utf8'))
        self.assertEqual(result['calls_answered'], 0)
        self.assertTrue(result['notification_collection_inactive'])


if __name__ == '__main__':unittest.main()
