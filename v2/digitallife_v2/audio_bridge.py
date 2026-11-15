"""Read-only call-route inventory. Device presence is not an end-to-end audio test."""
import argparse
import json
import re
import sys
from .safety import Blocked


class AudioBridge:
    """No live call adapter is enabled until independent duplex acceptance exists."""
    def answer_available(self, app, account):
        return False

    def status(self):
        return {'auto_answer_available': False, 'reason': 'CALL_DUPLEX_AUDIO_UNVERIFIED',
                'downlink_verified': False, 'uplink_verified': False,
                'two_way_conversation_verified': False, 'call_transport_implemented': False}


def assess_devices(devices, apis):
    endpoints = []
    pairs = {}
    for device in devices:
        if apis[device['hostapi']]['name'] != 'Windows WASAPI':continue
        item = {key: device[key] for key in ('name', 'max_input_channels', 'max_output_channels', 'default_samplerate')}
        endpoints.append(item)
        match = re.fullmatch(r'(CABLE(?:-[A-Z])?) (Input|Output) \(VB-Audio (?:Virtual )?Cable(?: [A-Z])?\)', item['name'])
        if match:
            direction = 'render' if match[2] == 'Input' else 'capture'
            channels = item['max_output_channels' if direction == 'render' else 'max_input_channels']
            if channels >= 1:pairs.setdefault(match[1], {}).setdefault(direction, []).append(item['name'])
    complete = {name: roles for name, roles in pairs.items() if all(len(roles.get(role, [])) == 1 for role in ('render', 'capture'))}
    return {'scope': 'endpoint_inventory_only', 'wasapi_endpoints': endpoints, 'isolated_virtual_pairs': sorted(complete),
            'separate_cable_route_candidate': len(complete) >= 2,
            'candidate_reason': 'TWO_ISOLATED_PAIRS_PRESENT_NOT_TESTED' if len(complete) >= 2 else 'SECOND_ISOLATED_CABLE_OR_PROCESS_LOOPBACK_NEEDED',
            **AudioBridge().status(), 'capture_started': False, 'playback_started': False,
            'audio_defaults_changed': False, 'messages_sent': 0, 'calls_answered': 0}


def inventory():
    try:
        import sounddevice as sd
        build = sys.getwindowsversion().build if sys.platform == 'win32' else None
        return {**assess_devices(sd.query_devices(), sd.query_hostapis()), 'windows_build': build,
                'process_loopback_api_candidate': build is not None and build >= 20348,
                'process_loopback_implemented': False}
    except ImportError:raise Blocked('CALL_AUDIO_INVENTORY_REQUIRES_LOCAL_AUDIO_ENV') from None


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(inventory(), ensure_ascii=False))
    return 0


if __name__ == '__main__':raise SystemExit(main())
