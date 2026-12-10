# -*- coding: utf-8 -*-
"""MCP 工具清单/禁提权断言 + CLI JSON 子命令（假服务层，全离线）。"""
import asyncio
import json
import os

import pytest

import aoqi_maa.cli as cli_mod
import aoqi_maa.mcp_server as mcp_mod
from aoqi_maa.mcp_server import TOOL_NAMES, build_server


class FakeService(object):
    mode = 'semi_auto'

    def __init__(self):
        self.calls = []

    def session_status(self):
        self.calls.append(('session_status', {}))
        return {"window_found": True, "mode": self.mode}

    def get_screen_state(self, save_screenshot=False):
        self.calls.append(('get_screen_state', {'save_screenshot': save_screenshot}))
        return {"page": "arena_home", "arena_submode": "legend"}

    def scan_opponents(self, mode=
            'arena', max_targets=5, slots=None):
        self.calls.append(('scan_opponents', {'mode': mode, 'slots': slots}))
        return {"ok": True, "targets": [{"slot_idx": 2, "snapshot_key": "k2"}]}

    def solve_counter(self, snapshot_key, mode=
            'arena', arena_submode=
            'legend', budget=
            'fast', top_k=3, deadline_sec=None):
        self.calls.append(('solve_counter', {'snapshot_key': snapshot_key, 'budget': budget, 'deadline_sec': deadline_sec}))
        return {"ok": True, "snapshot_key": snapshot_key,
                "candidates": [{"formation_code": "AQe2ExfQ==LEGEND"}],
                "disclaimer": "模拟参考（Wilson 95% 区间 + 相对排序），不承诺真实胜率"}

    def apply_and_fight(self, slot_idx, formation_code, wait_result=True):
        self.calls.append(('apply_and_fight', {'slot_idx': slot_idx}))
        return {"import_verified": True, "started": False,
                "awaiting_human_confirm": True}

    def recover_or_navigate(self, action):
        self.calls.append(('recover_or_navigate', {'action': action}))
        return {"ok": True, "action": action}

    def audit_last_battle(self, battle_capture_id=None, expected_win_rate=None, actual_outcome=None):
        self.calls.append(('audit_last_battle', {}))
        return {"status": "no_report_file", "is_upset": False}

    def emergency_stop(self, reason=
            'agent_requested'):
        self.calls.append(('emergency_stop', {'reason': reason}))
        return {"ok": True, "stopped": True, "reason": reason}

    def import_formation(self, formation_code, entry='arena_vs', slot_idx=None, check_backpack=True):
        self.calls.append(('import_formation', {'entry': entry, 'slot_idx': slot_idx, 'check_backpack': check_backpack}))
        return {"ok": True, "entry": entry, "import_verified": True, "preflight_ok": True}

    def paiwei_match_and_prepare(self, deadline_sec=90.0, match_wait_sec=45.0, top_k=3, wait_result=True):
        self.calls.append(('paiwei_match_and_prepare', {'deadline_sec': deadline_sec, 'match_wait_sec': match_wait_sec}))
        return {"ok": True, "awaiting_human_confirm": True, "import_verified": True, "preflight_ok": True}

    def precompute_cache(self, task='paiwei', max_opponents=5, budget='instant', top_k=3):
        self.calls.append(('precompute_cache', {'task': task, 'max_opponents': max_opponents}))
        return {"total": 1, "skipped_cached": 1, "solved_ok": 0, "failed": 0}


def _tool_names(server):
    tools = asyncio.run(server.list_tools())
    return sorted(t.name for t in tools)


def test_mcp_tool_list_matches_spec():
    server = build_server(service=FakeService())
    names = _tool_names(server)
    assert names == sorted(TOOL_NAMES)
    assert len(names) == 11
    assert 'aoqi_precompute_cache' in names  # Phase3 只读离线预热工具
    assert 'aoqi_import_formation' in names
    assert 'aoqi_paiwei_match_and_prepare' in names


def test_mcp_no_privilege_escalation_tools():
    text = ' '.join(TOOL_NAMES).lower()
    # 严禁出现：提权/改档/resume/解除暂停/解锁类工具名。
    for bad in ('full_auto', 'set_mode', 'resume', 'escalat', 'promote', 'unlock', 'bypass', 'elevate'):
        assert bad not in text, 'MCP 不应暴露提权工具：%s' % bad
    # 服务层同样不得长出这类方法（静态断言）。
    from aoqi_maa.service import AoqiMaaService
    for bad in ('set_mode', 'resume', 'promote', 'elevate', 'unlock', 'clear_pause'):
        assert not hasattr(AoqiMaaService, bad), '服务层不应有 %s 方法' % bad
    assert hasattr(AoqiMaaService, 'emergency_stop')
    assert hasattr(AoqiMaaService, 'import_formation')
    assert hasattr(AoqiMaaService, 'paiwei_match_and_prepare')


def test_mcp_source_has_no_resume_or_mode_setter():
    here = os.path.dirname(os.path.abspath(mcp_mod.__file__))
    with open(os.path.join(here, 'mcp_server.py'), encoding='utf-8') as fh:
        src = fh.read()
    # 允许文档字符串里写「不要 resume」，但不允许真的注册这类工具。
    assert "@server.tool(name='aoqi_resume')" not in src
    assert "@server.tool(name='aoqi_set_mode')" not in src
    assert "@server.tool(name='aoqi_promote')" not in src


def test_mcp_call_tool_roundtrip():
    server = build_server(service=FakeService())
    result = asyncio.run(server.call_tool('aoqi_session_status', {}))
    text = result.content[0].text
    payload = json.loads(text)
    assert payload['window_found'] is True


def test_mcp_tool_error_becomes_structured():
    class BoomService(FakeService):
        def session_status(self):
            raise RuntimeError('炸了')
    server = build_server(service=BoomService())
    result = asyncio.run(server.call_tool('aoqi_session_status', {}))
    payload = json.loads(result.content[0].text)
    assert payload['ok'] is False
    assert payload['error_code'] == 'tool_error'
    assert '炸了' in payload['error']


# ---------------------------------------------------------------- CLI
def test_cli_status_json(capsys):
    fake = FakeService()
    code = cli_mod.run(['status', '--json'], service=fake)
    out = capsys.readouterr().out.strip()
    payload = json.loads(out)
    assert code == 0
    assert payload['window_found'] is True
    assert fake.calls[0][0] == 'session_status'


def test_cli_solve_counter_json(capsys):
    fake = FakeService()
    code = cli_mod.run(['solve-counter', '--snapshot-key', 'k2', '--budget', 'instant', '--top-k', '3', '--json'], service=fake)
    payload = json.loads(capsys.readouterr().out.strip())
    assert code == 0
    assert payload['candidates'][0]['formation_code'] == 'AQe2ExfQ==LEGEND'


def test_cli_scan_slots_parsing(capsys):
    fake = FakeService()
    code = cli_mod.run(['scan-opponents', '--slots', '2', '--json'], service=fake)
    payload = json.loads(capsys.readouterr().out.strip())
    assert code == 0
    assert payload['targets'][0]['snapshot_key'] == 'k2'
    assert fake.calls[0][1]['slots'] == [2]


def test_cli_audit(capsys):
    fake = FakeService()
    code = cli_mod.run(['audit', '--expected-win-rate', '0.8', '--actual-outcome', 'lose', '--json'], service=fake)
    payload = json.loads(capsys.readouterr().out.strip())
    assert code == 0
    assert payload['status'] == 'no_report_file'



def test_cli_precompute_and_subcommand_game_mode(capsys):
    fake = FakeService()
    code = cli_mod.run(['precompute', '--task', 'paiwei', '--max-opponents', '2', '--budget', 'instant', '--json'], service=fake)
    payload = json.loads(capsys.readouterr().out.strip())
    assert code == 0 and payload['total'] == 1
    assert fake.calls[-1][0] == 'precompute_cache'
    # 子命令后传 --game-mode/--deadline-sec 不再报位置错误
    fake2 = FakeService()
    code2 = cli_mod.run(['solve-counter', '--snapshot-key', 'k2', '--game-mode', 'paiwei', '--deadline-sec', '12', '--json'], service=fake2)
    assert code2 == 0

def test_cli_unknown_subcommand_errors():
    with pytest.raises(SystemExit):
        cli_mod.run(['frobnicate'], service=FakeService())

# ---------------------------------------------------------------- 真实跨进程 stdio MCP（Step3+4 B1）
@pytest.mark.skipif(not os.path.exists(r'D:\aoqi-envs\maa-agent\Scripts\python.exe'),
                    reason='maa-agent 解释器不在本机，跳过跨进程握手')
def test_mcp_stdio_cross_process_handshake():
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    params = StdioServerParameters(
        command=r'D:\aoqi-envs\maa-agent\Scripts\python.exe',
        args=['-m', 'aoqi_maa.cli', 'serve-mcp', '--mode', 'observe',
              '--no-live', '--no-connect'],
        cwd=repo,
    )

    async def _run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = sorted(t.name for t in tools.tools)
                result = await session.call_tool('aoqi_session_status', {})
                text = result.content[0].text if result.content else ''
                payload = json.loads(text)
                return names, payload

    names, payload = asyncio.run(_run())
    assert names == sorted(TOOL_NAMES) and len(names) == 11
    assert isinstance(payload, dict)



def test_cli_import_formation_and_paiwei_match(capsys):
    fake = FakeService()
    code = cli_mod.run(['import-formation', '--formation-code', 'AQe2ExfQ==LEGEND',
                        '--entry', 'arena_home', '--slot-idx', '2', '--json'], service=fake)
    payload = json.loads(capsys.readouterr().out.strip())
    assert code == 0 and payload['ok'] is True
    assert fake.calls[-1][0] == 'import_formation'
    code2 = cli_mod.run(['paiwei-match', '--deadline-sec', '90', '--match-wait-sec', '45', '--json'], service=fake)
    payload2 = json.loads(capsys.readouterr().out.strip())
    assert code2 == 0 and payload2['ok'] is True
    assert fake.calls[-1][0] == 'paiwei_match_and_prepare'


# ---------------------------------------------------------------- 对抗审查 5 项回归（修复 1/2/3）
def _allows_null(schema, prop):
    '可选参数 schema 是否允许 null（anyOf 含 null const / type 含 null / anyOf+null）。'
    import json as _json
    text = _json.dumps(schema.get('properties', {}).get(prop, {}), ensure_ascii=False)
    return ('"null"' in text) or ('null' in text)


def test_mcp_optional_params_accept_explicit_null():
    # 修复 1：dsh 显式传 null 不得被 Pydantic 拒收（旧标注 list/float/int/str + =None 的 schema 不含 null）。
    server = build_server(service=FakeService())
    cases = [
        ('aoqi_import_formation', {'formation_code': 'AQe2ExfQ==LEGEND', 'entry': 'arena_vs', 'slot_idx': None}),
        ('aoqi_solve_counter', {'snapshot_key': 'x', 'deadline_sec': None}),
        ('aoqi_scan_opponents', {'slots': None}),
        ('aoqi_audit_last_battle', {'battle_capture_id': None, 'expected_win_rate': None, 'actual_outcome': None}),
    ]
    for name, args in cases:
        result = asyncio.run(server.call_tool(name, args))
        payload = json.loads(result.content[0].text) if result.content else {}
        assert payload.get('error_code') != 'tool_error', (name, payload)


def test_mcp_input_schemas_allow_null_for_optional_params():
    # 修复 1（schema 面）：11 工具里全部可空参数的 input_schema 必须允许 null。
    server = build_server(service=FakeService())
    tools = asyncio.run(server.list_tools())
    by_name = {t.name: t for t in tools}
    expectations = {
        'aoqi_scan_opponents': ['slots'],
        'aoqi_solve_counter': ['deadline_sec'],
        'aoqi_audit_last_battle': ['battle_capture_id', 'expected_win_rate', 'actual_outcome'],
        'aoqi_import_formation': ['slot_idx'],
    }
    for tool_name, props in expectations.items():
        tool = by_name[tool_name]
        schema = getattr(tool, 'inputSchema', None) or getattr(tool, 'input_schema', None) or {}
        for prop in props:
            assert _allows_null(schema, prop), (tool_name, prop, schema)


def _load_bgr_frame(name):
    import numpy as _np
    from PIL import Image
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(repo, 'output', 'maa_agent', 'poc', 'sample', name)
    if not os.path.exists(path):
        pytest.skip('实机截图不在本 checkout：' + name)
    rgb = _np.asarray(Image.open(path).convert('RGB'))
    return _np.ascontiguousarray(rgb[:, :, ::-1])


class _FrameController(object):
    driver = None
    last_error = ''

    def __init__(self, frame):
        self._frame = frame
        self.grabs = 0

    def screencap(self):
        self.grabs += 1
        return self._frame

    def click(self, x, y):
        return True

    def click_read_only(self, x, y):
        return True

    def input_formation_code(self, xy, code):
        return True


def _make_real_service(frame, tmp_path):
    from aoqi_maa.service import AoqiMaaService
    ctrl = _FrameController(frame)
    svc = AoqiMaaService(controller=ctrl, live_session=None, guard=None,
                         mode='semi_auto', start_live=False, connect_driver=False)
    # live_session=None 时构造会建真 LiveSession（未 start）；替换成假件避免碰真实监听。        
    class _FakeLive(object):
        def start(self):
            return {}

        def stop(self):
            return {}

        def status(self):
            return {'live_watcher_running': False, 'phase': None, 'pid': None, 'error': None, 'snapshot_count': 0, 'roster': {}}

        def list_snapshots(self):
            return []

        def get_snapshot(self, key):
            return None

        def wait_new_snapshot(self, prev_keys, timeout=4.0):
            return None

    svc.live = _FakeLive()
    return svc


def test_service_get_screen_state_paiwei_home_real_frame(tmp_path):
    # 修复 2（服务双模）：排位主页帧 -> paiwei_home（排位模板强证据优先于竞技场误判）。
    frame = _load_bgr_frame('live_paiwei_home.png')
    svc = _make_real_service(frame, tmp_path)
    state = svc.get_screen_state()
    assert state['page'] == 'paiwei_home', state


def test_service_get_screen_state_paiwei_prep_real_frame(tmp_path):
    frame = _load_bgr_frame('live_paiwei_prep.png')
    svc = _make_real_service(frame, tmp_path)
    state = svc.get_screen_state()
    assert state['page'] == 'paiwei_prep', state


def test_service_get_screen_state_paiwei_result_real_frame(tmp_path):
    frame = _load_bgr_frame('live_paiwei_result.png')
    svc = _make_real_service(frame, tmp_path)
    state = svc.get_screen_state()
    assert state['page'] == 'result', state


def test_service_get_screen_state_arena_home_real_frame(tmp_path):
    frame = _load_bgr_frame('sample_printwindow.png')
    svc = _make_real_service(frame, tmp_path)
    state = svc.get_screen_state()
    assert state['page'] == 'arena_home', state


def test_service_ensure_runtime_ready_self_heals_after_window_appears(tmp_path):
    # 修复 3：启动时无窗口记 driver_error -> 窗口出现 -> session_status 自动重绑清错并拉起 live。
    class FakeBackend(object):
        def is_minimized(self, hwnd):
            return False

    class FakeDriver(object):
        def __init__(self):
            self.backend = FakeBackend()
            self.top_hwnd = None
            self.target_hwnd = None
            self.last_backend_used = None
            self.ensure_calls = 0
            self.visible = False

        def find_top_window(self):
            return 4242 if self.visible else None

        def ensure_bound(self):
            self.ensure_calls += 1
            self.top_hwnd = 4242
            return 4242

        def bind(self):
            if not self.visible:
                raise RuntimeError('没有找到可见的 Air奥奇传说窗口')
            return self.ensure_bound()

    class FakeLive(object):
        def __init__(self):
            self.started = 0
            self.running = False

        def start(self):
            self.started += 1
            self.running = True
            return {}

        def stop(self):
            return {}

        def status(self):
            return {'live_watcher_running': self.running, 'phase': 'watching' if self.running else None,
                    'pid': None, 'error': None, 'snapshot_count': 0, 'roster': {}}

        def list_snapshots(self):
            return []

        def get_snapshot(self, key):
            return None

        def wait_new_snapshot(self, prev_keys, timeout=4.0):
            return None

    class FakeCtrl(object):
        last_error = ''

        def __init__(self, driver):
            self.driver = driver

        def screencap(self):
            return None

        def click(self, x, y):
            return True

        def click_read_only(self, x, y):
            return True

        def input_formation_code(self, xy, code):
            return True

    from aoqi_maa.service import AoqiMaaService
    driver = FakeDriver()
    live = FakeLive()
    svc = AoqiMaaService(controller=FakeCtrl(driver), live_session=live, guard=None,
                         mode='semi_auto', start_live=True, connect_driver=True)
    # 构造期：窗口未出现 -> bind 失败记 driver_error；live 构造期已 start 一次（start_live=True）。
    assert svc._driver_error and '没有找到' in svc._driver_error
    starts_before = live.started
    live.running = False  # 模拟监听掉线/未运行
    driver.visible = True  # 用户随后打开游戏
    status = svc.session_status()
    assert status['window_found'] is True
    assert status['driver_error'] is None, status
    assert svc._driver_error is None
    assert driver.ensure_calls >= 1  # 自动重绑
    assert live.started > starts_before  # 自动拉起 live
    assert status['live_watcher_running'] is True
