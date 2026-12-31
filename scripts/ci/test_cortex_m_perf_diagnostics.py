"""Synthetic diagnostic controls; no firmware build, Valgrind or simulator."""

import hashlib
import ast
import importlib.util
import json
import re
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "scripts/ci/cortex_m_perf_diagnostics.py"


def elf_bytes(debug=b"base-debug", *, address=0x08000000):
    data = bytearray(120)
    data[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHIIIIIHHHHHH", data, 16, 2, 40, 1, address + 1,
                     52, 0, 0x05000000, 52, 32, 1, 40, 0, 0)
    struct.pack_into("<IIIIIIII", data, 52, 1, 116, address, address, 4, 8, 5, 4)
    data[116:120] = b"\x00\xbf\xfe\xe7"
    return bytes(data) + debug


def annotation(total=10):
    return ("Events recorded:  Ir\nEvents shown:     Ir\n"
            f"{total}  PROGRAM TOTALS\n\nIr  file:function\n"
            "-------------------\n7  src/a.rs:start [cli]\n3  src/b.rs:spin [cli]\n")



RETENTION_LINE = '          retention-days: 2\n'
UPSTREAM_RETENTION_UPLOADS = ('          name: cortex-m-oracle-evidence\n',
                              '          name: identity-${{ matrix.side }}\n',
                              '          name: identity-report\n')
# Upstream 11993d5236 tightened the fork's perf-evidence upload from 7 to 3 days, later 2.
PERF_EVIDENCE_RETENTION = ('          name: cortex-m-perf-evidence\n          retention-days: 2\n',
                           '          name: cortex-m-perf-evidence\n          retention-days: 7\n')
RELOCK_E3FA50BB = 'scripts/ci/fixtures/cortex_m_perf_relock_e3fa50bb.json'


SYNC_7A608457 = 'scripts/ci/fixtures/cortex_m_perf_successor_7a608457.json'


STREAMING_5863BA67 = 'scripts/ci/fixtures/cortex_m_perf_successor_5863ba67.json'



STM32_2D395D00 = 'scripts/ci/fixtures/cortex_m_perf_successor_2d395d00.json'



SYNC_20A3A33F = 'scripts/ci/fixtures/cortex_m_perf_successor_20a3a33f.json'


def reverse_dec30_additions(root):
    """Check the six new chip profiles and recover the exact earlier file."""
    data = (root / SYNC_20A3A33F).read_bytes()
    if hashlib.sha256(data).hexdigest() != '66bbb35682538b0544d2b549e891182c1fb3378ce3f17a33e2a9bba8ecda7f0d':
        raise AssertionError('20a3a33f reference provenance')
    record = json.loads(data)
    path = 'scripts/perf/baselines.json'
    current = (root / path).read_bytes()
    if hashlib.sha256(current).hexdigest() != record['successor_sha256']:
        raise AssertionError(path)
    added = record['added_references']
    suffix = b',\n' + json.dumps(added, indent=2).encode()[2:-2] + b'\n}\n'
    if not current.endswith(suffix):
        raise AssertionError(path)
    previous = current[:-len(suffix)] + b'\n}\n'
    if hashlib.sha256(previous).hexdigest() != record['predecessor_sha256']:
        raise AssertionError(path)
    return previous.decode()


def reverse_stm32_additions(root):
    """Check both initial STM32 readings and recover the exact earlier file."""
    data = (root / STM32_2D395D00).read_bytes()
    if hashlib.sha256(data).hexdigest() != 'fad2b0762e98bd051944b3ccae3a24e6892132d889807e7f1389a256970b3152':
        raise AssertionError('STM32 reference provenance')
    record = json.loads(data)
    path = 'scripts/perf/baselines.json'
    current = reverse_dec30_additions(root).encode()
    if hashlib.sha256(current).hexdigest() != record['successor_sha256']:
        raise AssertionError(path)
    added = record['added_references']
    suffix = b',\n' + json.dumps(added, indent=2).encode()[2:-2] + b'\n}\n'
    if not current.endswith(suffix):
        raise AssertionError(path)
    previous = current[:-len(suffix)] + b'\n}\n'
    if hashlib.sha256(previous).hexdigest() != record['predecessor_sha256']:
        raise AssertionError(path)
    return previous.decode()


def reverse_streaming_retention(root):
    """Undo only the reviewed asset I/O changes before checking the earlier pins."""
    data = (root / STREAMING_5863BA67).read_bytes()
    if hashlib.sha256(data).hexdigest() != 'fdf44bb4f3298242fa37242b20e3208c24d0df97242d3adf60539bad377922dc':
        raise AssertionError('5863ba67 retention provenance')
    record = json.loads(data)
    path = record['path']
    current = (root / path).read_bytes()
    # Undo exactly the new AXISRAM2 fixture before replaying the I/O edits.
    addition = b'''    # N657 AXISRAM2. The spin ELF has no FSBL header, so its valid
    # vector table is at the slot base, as preferred by Machine::reset.
    ("arm", 0x34180000, 0x341C0000): ("stm32n6", SPIN_CORTEX_M),
'''
    if hashlib.sha256(current).hexdigest() != 'cad7f2db2b155f5bca10962272d0d0b249358ac1f3bc9914f9c1168b9a205f75':
        raise AssertionError(path)
    if current.count(addition) != 1:
        raise AssertionError(path)
    current = current.replace(addition, b'', 1)
    if hashlib.sha256(current).hexdigest() != record['successor_sha256']:
        raise AssertionError(path)
    restored = current.decode()
    for change in record['replacements']:
        if restored.count(change['after']) != 1:
            raise AssertionError(path)
        restored = restored.replace(change['after'], change['before'], 1)
    if hashlib.sha256(restored.encode()).hexdigest() != record['predecessor_sha256']:
        raise AssertionError(path)
    return restored


def reverse_7a608457_successor(root):
    """Check the longer batch sample and new profiles before replaying older controls."""
    data = (root / SYNC_7A608457).read_bytes()
    if hashlib.sha256(data).hexdigest() != 'd19b76a3ef55a40518064c6fb5b8ea591e9801dbe7616ffbb88c3ba6bdb3383b':
        raise AssertionError('7a608457 sync provenance')
    record = json.loads(data)
    restored = {}
    for entry in record['source_transitions']:
        path = entry['path']
        current = (reverse_streaming_retention(root) if path == 'scripts/perf/board_perf.py'
                   else reverse_stm32_additions(root))
        if hashlib.sha256(current.encode()).hexdigest() != entry['successor_sha256']:
            raise AssertionError(path)
        source = current
        for change in entry['replacements']:
            if source.count(change['after']) != 1:
                raise AssertionError(path)
            source = source.replace(change['after'], change['before'], 1)
        if hashlib.sha256(source.encode()).hexdigest() != entry['predecessor_sha256']:
            raise AssertionError(path)
        if path.endswith('baselines.json'):
            old = json.loads(source)
            added = record['added_references']
            if old.keys() & added.keys() or json.loads(current) != {**old, **added}:
                raise AssertionError(path)
        restored[path] = source
    return restored


def reverse_relock_e3fa50bb(root):
    """Reverse the reviewed e3fa50bb stale-baseline re-lock; return predecessor texts.

    The re-lock may only LOWER rows that board_perf.py flagged stale in the
    recorded CI run, each to its recorded CI measurement. Anything else in the
    restored delta (a raised, added or removed row, another key) is refused.
    """
    path = root / RELOCK_E3FA50BB
    if hashlib.sha256(path.read_bytes()).hexdigest() != '596f5c5abd08fa6ff2b9dd02467ca43d583229325281e0a851d21da166af917d':
        raise AssertionError('reviewed e3fa50bb re-lock fixture')
    record = json.loads(path.read_text())
    if record['kind'] != 'reviewed-ci-relock-of-stale-baselines':
        raise AssertionError('reviewed e3fa50bb re-lock fixture')
    if [entry['path'] for entry in record['source_transitions']] != ['scripts/perf/baselines.json']:
        raise AssertionError('reviewed e3fa50bb re-lock fixture')
    out = reverse_7a608457_successor(root)
    for entry in record['source_transitions']:
        current = out[entry['path']]
        if hashlib.sha256(current.encode()).hexdigest() != entry['successor_sha256']:
            raise AssertionError(entry['path'])
        source = current
        for replacement in entry['replacements']:
            if source.count(replacement['after']) != 1:
                raise AssertionError(entry['path'])
            source = source.replace(replacement['after'], replacement['before'], 1)
        if hashlib.sha256(source.encode()).hexdigest() != entry['predecessor_sha256']:
            raise AssertionError(entry['path'])
        old, new = json.loads(source), json.loads(current)
        if set(old) != set(new):
            raise AssertionError('re-lock added or removed a board')
        changed = {}
        for board in old:
            if set(old[board]) != set(new[board]):
                raise AssertionError('re-lock changed the modes of ' + board)
            for mode, value in new[board].items():
                if value != old[board][mode]:
                    changed.setdefault(board, {})[mode] = {'baseline': old[board][mode], 'measured': value}
        if changed != record['relocked']:
            raise AssertionError('re-lock delta differs from the recorded CI measurements')
        for board, modes in changed.items():
            for mode, pair in modes.items():
                if not pair['measured'] < pair['baseline'] * (1 - 0.10):
                    raise AssertionError('re-lock row was not stale: %s %s' % (board, mode))
        out[entry['path']] = source
    return out


def reverse_b2c3e197_successor(root, sources=None):
    """Reverse the reviewed b2c3e197 sync insertions; return predecessor texts.

    `sources` carries texts already restored by a newer reviewed layer.
    """
    sources = reverse_relock_e3fa50bb(root) if sources is None else sources
    path = root / 'scripts/ci/fixtures/cortex_m_perf_successor_b2c3e197.json'
    if hashlib.sha256(path.read_bytes()).hexdigest() != '3df6f9a136bda1e3639800f36d1ada05fa058b0312c211bdf8e1d7e897642555':
        raise AssertionError('reviewed b2c3e197 successor fixture')
    record = json.loads(path.read_text())
    out = dict(sources)
    for entry in record['source_transitions']:
        source = sources.get(entry['path'], (root / entry['path']).read_text())
        if hashlib.sha256(source.encode()).hexdigest() != entry['successor_sha256']:
            raise AssertionError(entry['path'])
        for replacement in entry['replacements']:
            if source.count(replacement['after']) != 1:
                raise AssertionError(entry['path'])
            source = source.replace(replacement['after'], replacement['before'], 1)
        if hashlib.sha256(source.encode()).hexdigest() != entry['predecessor_sha256']:
            raise AssertionError(entry['path'])
        out[entry['path']] = source
    return out

class DiagnosticsControls(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("diagnostics", PATH)
        if PATH.exists():
            self.diag = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.diag)
        else:
            self.diag = types.SimpleNamespace(inspect_elf=lambda *a: None,
                                              parse_annotation=lambda *a: None)
        spec = importlib.util.spec_from_file_location("perf", ROOT / "scripts/ci/cortex_m_perf_evidence.py")
        self.perf = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.perf)
        self.temp = tempfile.TemporaryDirectory(prefix="cortex-diagnostic-controls-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)

    def elf(self, name="firmware", data=None):
        path = self.path / name; path.write_bytes(elf_bytes() if data is None else data)
        return path

    def test_real_load_descriptor_preserves_full_hash_and_zero_fill(self):
        path = self.elf(); proof = self.diag.inspect_elf(path)
        self.assertIsNotNone(proof, "missing real ELF load descriptor")
        self.assertEqual(proof["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(proof["image"]["entry"], 0x08000001)
        self.assertEqual(proof["image"]["segments"][0]["zero_fill"], 4)
        self.assertEqual(proof["image"]["segments"][0]["permissions"], 5)

    def test_debug_difference_is_not_a_normalized_full_file_hash(self):
        a = self.diag.inspect_elf(self.elf("a", elf_bytes(b"source-base")))
        b = self.diag.inspect_elf(self.elf("b", elf_bytes(b"source-head")))
        self.assertIsNotNone(a, "missing ELF proof")
        self.assertEqual(a["image"], b["image"])
        self.assertNotEqual(a["sha256"], b["sha256"])

    def test_each_loaded_image_semantic_difference_is_detected(self):
        original = elf_bytes(); reference = self.diag.inspect_elf(self.elf("base", original))
        self.assertIsNotNone(reference, "missing ELF proof")
        for offset, value in ((24,0x08000003),(36,0x04000000),(60,0x08000004),
                              (64,0x08000004),(72,12),(76,7),(80,8),(116,0x1234)):
            data = bytearray(original); struct.pack_into("<I", data, offset, value)
            with self.subTest(offset=offset):
                try:
                    changed = self.diag.inspect_elf(self.elf("changed",data))
                except ValueError:
                    continue
                self.assertNotEqual(reference["image"], changed["image"])

    def test_malformed_truncated_overlarge_and_unbounded_elf_fail(self):
        cases = [b"", b"not ELF", elf_bytes()[:70], elf_bytes()+b"x"*524288]
        for offset, fmt, value in ((4,"B",2),(5,"B",2),(18,"H",62),(42,"H",0),
                                   (44,"H",0),(44,"H",65),(56,"I",99999),
                                   (68,"I",9),(72,"I",0xffffffff),(76,"I",8)):
            data=bytearray(elf_bytes());struct.pack_into("<"+fmt,data,offset,value);cases.append(data)
        for data in cases:
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                self.diag.inspect_elf(self.elf("bad",data))

    def test_annotation_requires_actual_self_costs_and_equal_raw_total(self):
        proof = self.diag.parse_annotation(annotation().encode(), 10)
        self.assertIsNotNone(proof, "missing function-cost evidence")
        self.assertEqual(proof["total_ir"],10)
        self.assertEqual([r["ir"] for r in proof["functions"]],[7,3])
        self.assertEqual(proof["self_cost_sum"],10)

    def test_annotation_fakepass_inconsistent_missing_or_oversize_fails(self):
        good=annotation()
        cases=[b"",good.replace('10  PROGRAM TOTALS','11  PROGRAM TOTALS').encode(),
               good.replace('PROGRAM TOTALS','PROGRAM TOTALS (calculated)').encode(),
               good.replace('3  src/b.rs:spin','2  src/b.rs:spin').encode(),
               good.replace('Ir  file:function','X  file:function').encode(),
               good.replace('3  src/b.rs:spin','3  src/a.rs:start').encode(),
               good.replace('10  PROGRAM TOTALS','1,,0  PROGRAM TOTALS').encode(),
               (good+'x'*65536).encode()]
        for data in cases:
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                self.diag.parse_annotation(data,10)

    def test_overlapping_load_ranges_are_not_accepted(self):
        data=bytearray(elf_bytes()[:116]+b'\0'*40)
        struct.pack_into('<H',data,44,2)
        struct.pack_into('<IIIIIIII',data,52,1,148,0x08000000,0x08000000,4,8,5,4)
        struct.pack_into('<IIIIIIII',data,84,1,152,0x08000004,0x08000004,4,8,6,4)
        data[148:156]=b'\0\xbf\xfe\xe7'*2
        with self.assertRaises(ValueError):self.diag.inspect_elf(self.elf('overlap',data))

    def modules(self, changed=False, skipped=False):
        modules={};sources={};calls=[]
        for side in ('base','head'):
            source=self.path/side;source.mkdir();sources[side]=source
            paths={}
            for name,address in (('nrf',0),('stm32',0x08000000)):
                path=source/('perf-spin-'+name)
                data=elf_bytes(side.encode(),address=address)
                if changed and side=='head' and name=='stm32':
                    data=bytearray(data);data[116]=1
                path.write_bytes(data);paths[name]=path
            def build(names,side=side,paths=paths):
                calls.append((side,set(names),os.getcwd()))
                return paths, {'nrf':'missing toolchain'} if skipped else {}
            modules[side]=types.SimpleNamespace(build_fixtures=build,subprocess=subprocess,
                discover_chips=lambda:{},plan_coverage=lambda _:({'nrf52840':'nrf','stm32f405':'stm32','stm32l476':'stm32'},{}),
                fixture_for=lambda chip:chip,
                fixture_origins=lambda name:(0 if name=='nrf' else 0x08000000,0x20000000))
        return modules,sources,calls

    def prepare(self,**kwargs):
        self.assertTrue(hasattr(self.diag,'prepare_common_fixtures'),"missing common-input protocol")
        modules,sources,calls=self.modules(**kwargs)
        output=self.path/'evidence';output.mkdir()
        common=self.diag.prepare_common_fixtures(modules,sources,output,self.perf.Budget(),self.perf.BoundedRunner)
        return common,modules,sources,calls,output

    def test_original_builders_run_once_each_and_four_originals_retained(self):
        common,modules,sources,calls,out=self.prepare()
        self.assertEqual([c[:2] for c in calls],[('base',{'nrf','stm32'}),('head',{'nrf','stm32'})])
        self.assertEqual([c[2] for c in calls],[str(sources['base']),str(sources['head'])])
        self.assertEqual(len(list((out/'fixtures').glob('*/*.elf'))),6)
        self.assertEqual(common.evidence['originals']['base']['nrf']['image'],common.evidence['originals']['head']['nrf']['image'])
        self.assertNotEqual(common.evidence['originals']['base']['nrf']['sha256'],common.evidence['originals']['head']['nrf']['sha256'])
        for path in common.paths.values():
            self.assertEqual(path.stat().st_mode & 0o222,0)
        self.assertIs(modules['base'].subprocess,subprocess)

    def test_actual_original_build_function_keeps_argv_origin_and_provenance(self):
        import shutil
        node=next(n for n in ast.parse((ROOT/'scripts/perf/board_perf.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='build_fixtures')
        modules={};sources={}
        for side in ('base','head'):
            source=self.path/side;source.mkdir();sources[side]=source
            module=types.ModuleType('fixture_'+side)
            spec=types.SimpleNamespace(builder='cargo',toolchain=None,target='thumbv6m-none-eabi',crate='firmware-perf-spin',directory=None,features=None,env_origins=True,optional=False)
            module.__dict__.update(Path=Path,sys=sys,os=os,shutil=shutil,REPO_ROOT=source,FIXTURE_DIR=source/'target/perf-fixtures',subprocess=subprocess,
                fixture_spec=lambda _:spec,toolchain_available=lambda _:True,
                fixture_origins=lambda name:(0 if name=='nrf' else 0x08000000,0x20000000),
                _path_with_xtensa_linker=lambda target,path:path,
                discover_chips=lambda:{},plan_coverage=lambda _:({'nrf52840':'nrf','stm32f405':'stm32','stm32l476':'stm32'},{}))
            exec(compile(ast.Module(body=[node],type_ignores=[]),'original-build-fixtures','exec'),module.__dict__)
            modules[side]=module
        out=self.path/'evidence';out.mkdir();calls=[]
        def compiler_control(command,**kwargs):
            self.assertEqual(command,['cargo','build','--release','--target','thumbv6m-none-eabi','-p','firmware-perf-spin'])
            env=kwargs['env'];source=Path(kwargs['cwd']);flash=int(env['LABWIRED_PERF_FLASH_ORIGIN'],16)
            self.assertEqual(env['LABWIRED_PERF_RAM_ORIGIN'],'0x20000000')
            path=source/'target/thumbv6m-none-eabi/release/firmware-perf-spin';path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(elf_bytes(source.name.encode(),address=flash));calls.append((source.name,flash))
            result=subprocess.CompletedProcess(command,0,b'synthetic compiler receipt',b'');result.producer_exit_code=0;return result
        with mock.patch.object(self.perf,'collect',side_effect=compiler_control):
            common=self.diag.prepare_common_fixtures(modules,sources,out,self.perf.Budget(),self.perf.BoundedRunner)
        self.assertEqual(calls,[('base',0),('base',0x08000000),('head',0),('head',0x08000000)])
        for side in ('base','head'):
            self.assertEqual(len(common.evidence['build_commands'][side]),2)
            self.assertIs(modules[side].subprocess,subprocess)
            self.assertTrue((out/f'fixture-build/{side}-child-01.json').exists())
        self.assertEqual(common.evidence['originals']['base']['nrf']['image']['entry'],1)

    def test_changed_loaded_image_or_skipped_build_does_not_freeze_common_pair(self):
        for kwargs in ({'changed':True},{'skipped':True}):
            with self.subTest(kwargs=kwargs):
                with tempfile.TemporaryDirectory() as tmp:
                    self.path=Path(tmp)
                    with self.assertRaises(ValueError):self.prepare(**kwargs)
                    self.assertFalse((self.path/'evidence/fixtures/common').exists())

    def test_scoped_builder_replacement_restores_original_even_on_error(self):
        common,modules,sources,calls,out=self.prepare();module=modules['head'];original=module.build_fixtures
        with self.assertRaisesRegex(ValueError,'injected'):
            with common.install(module):
                paths,skipped=module.build_fixtures({'nrf','stm32'})
                self.assertEqual(paths,common.paths);self.assertFalse(skipped)
                with self.assertRaises(ValueError):module.build_fixtures({'nrf'})
                raise ValueError('injected')
        self.assertIs(module.build_fixtures,original)
        self.assertEqual(len(calls),2)

    def test_whole_file_mutation_and_wrong_path_are_rejected(self):
        common,modules,sources,calls,out=self.prepare()
        path=common.paths['nrf'];before=common.verify(path)
        self.assertEqual(before['sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
        with self.assertRaises(ValueError):common.verify(sources['head']/'perf-spin-nrf')
        path.chmod(0o600);path.write_bytes(path.read_bytes()+b'x');path.chmod(0o444)
        with self.assertRaises(ValueError):common.verify(path)

    def test_original_measure_once_keeps_argv_and_annotates_before_temp_cleanup(self):
        self.assertTrue(hasattr(self.diag,'annotate_call'),'missing pre-cleanup diagnostic hook')
        import re
        from collections import namedtuple
        node=next(n for n in ast.parse((ROOT/'scripts/perf/board_perf.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='measure_once')
        # measure_once now hands the strict-grid witness to parse_quiescent_witness
        # (reviewed board_perf re-pin); run the actual helper beside it.
        witness=next(n for n in ast.parse((ROOT/'scripts/perf/board_perf.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='parse_quiescent_witness')
        common,modules,sources,calls,out=self.prepare()
        paths=[];commands=[]
        module=types.SimpleNamespace(IREFS_RE=re.compile(r'^==\d+== I refs: ([\d,]+)',re.M),
            BATCHED_RE=re.compile(r'^\[batched\] instructions=(\d+) batches=(\d+) steps_per_batch=([\d.]+) tick_interval=(\d+)',re.M))
        runner=self.perf.BoundedRunner(module,'base',out,[],self.perf.Budget(),common)
        def produce(command,**kwargs):
            commands.append(command)
            path=Path(next(a.split('=',1)[1] for a in command if a.startswith('--callgrind-out-file=')))
            path.write_text('synthetic raw');paths.append(path)
            stderr=b'==1== I refs: 10\n[batched] instructions=200000 batches=200 steps_per_batch=1000 tick_interval=1024\n'
            result=subprocess.CompletedProcess(command,0,b'',stderr);result.producer_exit_code=0;return result
        def annotate(command,ir,prefix,*args):
            path=Path(next(a.split('=',1)[1] for a in command if a.startswith('--callgrind-out-file=')))
            self.assertTrue(path.is_file(),'temporary file already deleted');self.assertEqual(ir,10)
            return dict(total_ir=10,function_count=2)
        cli=self.elf('cli')
        namespace=dict(Path=Path,Run=namedtuple('Run','irefs instructions steps_per_batch tick_interval quiescent_max_retired',defaults=(None,None,None,None)),
            os=os,re=re,tempfile=tempfile,subprocess=runner,MODE_BATCH='batch',MODE_STEP='step',
            IREFS_RE=module.IREFS_RE,BATCHED_RE=module.BATCHED_RE,ModeNotTakenError=ValueError,
            MIN_RECOMMENDED_TICK_INTERVAL=1024)
        exec(compile(ast.Module(body=[node,witness],type_ignores=[]),'original-measure-once','exec'),namespace)
        with mock.patch.object(self.perf,'collect',side_effect=produce),mock.patch.object(self.diag,'annotate_call',side_effect=annotate),mock.patch.dict(sys.modules,cortex_m_perf_diagnostics=self.diag):
            # The real caller passes the chip as a string (chip_arg = str(chip));
            # a Path is refused by the bounded argv guard (near-miss below).
            result=namespace['measure_once'](cli,'configs/chips/stm32l476.yaml',common.paths['stm32'],200000,'batch')
        self.assertEqual(result.irefs,10);self.assertFalse(paths[0].exists())
        self.assertEqual(commands[0][:2],['valgrind','--tool=callgrind'])
        self.assertEqual(commands[0][3:],['--cache-sim=no','--branch-sim=no',str(cli),'run','--chip','configs/chips/stm32l476.yaml','--firmware',str(common.paths['stm32']),'--max-steps','200000','--batched'])
        self.assertEqual(runner.rows[0]['fixture_before_sha256'],runner.rows[0]['fixture_after_sha256'])

    def test_mutating_failed_producer_retains_original_logs_and_exit(self):
        import re
        common,modules,sources,calls,out=self.prepare()
        module=types.SimpleNamespace(IREFS_RE=re.compile('unused'),BATCHED_RE=re.compile('unused'))
        runner=self.perf.BoundedRunner(module,'base',out,[],self.perf.Budget(),common)
        fixture=common.paths['nrf']
        def produce(command,**kwargs):
            fixture.chmod(0o600);fixture.write_bytes(fixture.read_bytes()+b'mutation');fixture.chmod(0o444)
            result=subprocess.CompletedProcess(command,7,b'original stdout',b'original stderr');result.producer_exit_code=7;return result
        cmd=['valgrind','cli','run','--chip','configs/chips/nrf52840.yaml','--firmware',str(fixture),'--max-steps','200000']
        with mock.patch.object(self.perf,'collect',side_effect=produce),self.assertRaisesRegex(ValueError,'exit=7'):
            runner.run(cmd,capture_output=True,text=True,env={'LABWIRED_ARM_SINGLE_STEP':'1'})
        self.assertEqual((out/'base-child-01.stdout').read_bytes(),b'original stdout')
        child=json.loads((out/'base-child-01.json').read_text());self.assertEqual(child['exit_code'],7)
        self.assertIn('fixture_validation_error',child)

    def test_shared_retained_budget_fails_without_unbounded_fixture_copy(self):
        modules,sources,calls=self.modules();out=self.path/'evidence';out.mkdir()
        with self.assertRaises(ValueError):
            self.diag.prepare_common_fixtures(modules,sources,out,self.perf.Budget(100),self.perf.BoundedRunner)
        self.assertFalse((out/'fixtures/common').exists())

    def test_exhausted_collector_retains_original_exit_and_fixture_proof(self):
        common,modules,sources,calls,out=self.prepare()
        runner=self.perf.BoundedRunner(types.SimpleNamespace(),'base',out,[],self.perf.Budget(10000),common)
        fixture=common.paths['nrf']
        def exhaust(command,**kwargs):
            kwargs['budget'].remaining=0
            result=subprocess.CompletedProcess(command,125,b'capped stdout',b'capped stderr')
            result.producer_exit_code=-15
            return result
        cmd=['valgrind','cli','run','--chip','configs/chips/nrf52840.yaml','--firmware',str(fixture),'--max-steps','200000']
        with mock.patch.object(self.perf,'collect',side_effect=exhaust),self.assertRaisesRegex(ValueError,'exit=125'):
            runner.run(cmd,capture_output=True)
        child=json.loads((out/'base-child-01.json').read_text())
        self.assertEqual((child['exit_code'],child['producer_exit_code']),(125,-15))
        self.assertEqual(child['fixture_before'],child['fixture_after'])
        self.assertEqual((out/'base-child-01.stdout').read_bytes(),b'capped stdout')
        self.assertEqual((out/'base-child-01.stderr').read_bytes(),b'capped stderr')

    def test_insufficient_metadata_budget_rejects_before_producer(self):
        common,modules,sources,calls,out=self.prepare()
        runner=self.perf.BoundedRunner(types.SimpleNamespace(),'base',out,[],self.perf.Budget(1),common)
        cmd=['valgrind','cli','run','--chip','configs/chips/nrf52840.yaml','--firmware',str(common.paths['nrf']),'--max-steps','200000']
        result=subprocess.CompletedProcess(cmd,125,b'',b'');result.producer_exit_code=-15
        with mock.patch.object(self.perf,'collect',return_value=result) as collect,self.assertRaises(ValueError):
            runner.run(cmd,capture_output=True)
        collect.assert_not_called()

    def test_builder_exception_restores_cwd_argv_environment_and_subprocess(self):
        modules,sources,calls=self.modules();out=self.path/'evidence';out.mkdir()
        before=(os.getcwd(),sys.argv[:],dict(os.environ),modules['base'].subprocess)
        def failed(names):
            os.environ['DIAGNOSTIC_CONTROL_MARKER']='private fixture';sys.argv=['mutated']
            raise RuntimeError('original builder failure')
        modules['base'].build_fixtures=failed
        with self.assertRaisesRegex(RuntimeError,'original builder failure'):
            self.diag.prepare_common_fixtures(modules,sources,out,self.perf.Budget(),self.perf.BoundedRunner)
        self.assertEqual((os.getcwd(),sys.argv,dict(os.environ),modules['base'].subprocess),before)

    def test_annotation_overflow_retains_bounded_output_and_failure_status(self):
        executable=self.path/'callgrind_annotate'
        executable.write_text('#!/usr/bin/env python3\nimport os\nos.write(1,b"x"*300000)\nimport time;time.sleep(5)\n');executable.chmod(0o755)
        raw=self.path/'cg.out';raw.write_text('synthetic input')
        with mock.patch.dict(os.environ,PATH=str(self.path)+os.pathsep+os.environ['PATH']),self.assertRaises(ValueError):
            self.diag.annotate_call(['valgrind','--callgrind-out-file='+str(raw)],10,self.path/'failed',self.perf.collect,self.perf.Budget(),self.perf.sha256)
        self.assertEqual((self.path/'failed.callgrind.stdout').stat().st_size,262144)
        metadata=self.path/'failed.callgrind.json'
        self.assertTrue(metadata.exists(),'annotation failure lost collector metadata')
        self.assertEqual((json.loads(metadata.read_text())['exit_code'],json.loads(metadata.read_text())['producer_exit_code']),(125,-15))

    def large_official_annotation(self):
        import shutil
        executable = shutil.which('callgrind_annotate')
        if executable is None:self.skipTest('official annotator absent; no large-table proof')
        raw = self.path/'large.cg.out'
        text = 'version: 1\npositions: line\nevents: Ir\nsummary: 700\nob=/synthetic/cli\nfl=src/qualification.rs\n'
        for index in range(700):
            text += f'fn=unique_function_{index:04d}_' + 'x'*120 + '\n1 1\n'
        raw.write_text(text+'totals: 700\n')
        argv = [executable,'--show=Ir','--sort=Ir','--threshold=100','--show-percs=no',
                '--auto=no','--inclusive=no','--tree=none',str(raw)]
        reference = self.perf.collect(argv,timeout=30,stream_limit=262144,budget=self.perf.Budget())
        self.assertEqual(reference.returncode,0)
        self.assertEqual(reference.stderr,b'')
        self.assertGreater(len(reference.stdout),65536)
        self.assertLessEqual(len(reference.stdout),262144)
        return raw,reference.stdout

    def test_official_complete_table_above_64k_retains_exact_self_costs(self):
        raw,reference = self.large_official_annotation()
        prefix = self.path/'large'
        proof = None
        with mock.patch.object(self.perf,'collect',wraps=self.perf.collect) as collect:
            try:
                proof = self.diag.annotate_call(['valgrind','--callgrind-out-file='+str(raw)],700,
                    prefix,collect,self.perf.Budget(5*1024*1024),self.perf.sha256)
            except ValueError:
                pass  # Assert actual retained status before requiring the complete proof.
        self.assertEqual(collect.call_count,1,'annotation must never retry or raise caps automatically')
        metadata = json.loads((self.path/'large.callgrind.json').read_text())
        self.assertEqual(metadata['exit_code'],0,'valid official table was truncated by the annotation cap')
        self.assertIsNotNone(proof)
        self.assertEqual((proof['total_ir'],proof['self_cost_sum'],proof['function_count']),(700,700,700))
        self.assertEqual((self.path/'large.callgrind.stdout').read_bytes(),reference)
        self.assertEqual(proof['annotation_sha256'],hashlib.sha256(reference).hexdigest())
        self.assertEqual(proof['input_sha256'],hashlib.sha256(raw.read_bytes()).hexdigest())
        self.assertEqual(collect.call_args.kwargs['timeout'],30)
        self.assertEqual(collect.call_args.kwargs['stream_limit'],262144)

    def test_large_official_table_still_fails_when_shared_5m_budget_is_consumed(self):
        raw,reference = self.large_official_annotation()
        self.assertGreater(len(reference),70*1024)
        budget = self.perf.Budget(5*1024*1024)
        budget.remaining = 8192+70*1024  # Prior observations consumed the rest of the same shared budget.
        with mock.patch.object(self.perf,'collect',wraps=self.perf.collect) as collect,self.assertRaises(ValueError):
            self.diag.annotate_call(['valgrind','--callgrind-out-file='+str(raw)],700,
                self.path/'budget',collect,budget,self.perf.sha256)
        self.assertEqual(collect.call_count,1)
        self.assertIs(collect.call_args.kwargs['budget'],budget)
        self.assertEqual(budget.remaining,0)
        self.assertEqual((self.path/'budget.callgrind.stdout').stat().st_size,70*1024)
        metadata = json.loads((self.path/'budget.callgrind.json').read_text())
        self.assertEqual(metadata['exit_code'],125)
        self.assertIsInstance(metadata['producer_exit_code'],int)
        self.assertLessEqual((self.path/'budget.callgrind.json').stat().st_size,8192)

    def test_annotation_metadata_reservation_fails_before_starting_producer(self):
        raw = self.path/'cg.out';raw.write_text('synthetic input')
        with mock.patch.object(self.perf,'collect') as collect,self.assertRaises(ValueError):
            self.diag.annotate_call(['valgrind','--callgrind-out-file='+str(raw)],10,
                self.path/'not-started',collect,self.perf.Budget(8191),self.perf.sha256)
        collect.assert_not_called()
        self.assertFalse((self.path/'not-started.callgrind.stdout').exists())

    def test_annotation_new_cap_row_count_and_name_bounds_remain_strict(self):
        prefix = 'Events shown: Ir\n4097 PROGRAM TOTALS\nIr file:function\n'
        rows = ''.join(f'1 src/a.rs:function_{index}\n' for index in range(4097))
        over_rows = (prefix+rows).encode()
        self.assertLess(len(over_rows),262144)
        long_name = ('Events shown: Ir\n1 PROGRAM TOTALS\nIr file:function\n1 src:'+'x'*2045+'\n').encode()
        over_cap = annotation().encode()+b' '*262144
        for data,total in ((over_rows,4097),(long_name,1),(over_cap,10)):
            with self.subTest(length=len(data)),self.assertRaises(ValueError):
                self.diag.parse_annotation(data,total)

    def test_missing_or_sparse_oversized_callgrind_input_never_starts_annotator(self):
        for huge in (False,True):
            raw=self.path/'input'
            if huge:
                with raw.open('wb') as stream:stream.truncate(64*1024*1024+1)
            with mock.patch.object(self.perf,'collect') as collect,self.assertRaises(ValueError):
                self.diag.annotate_call(['valgrind','--callgrind-out-file='+str(raw)],10,self.path/'owned',collect,self.perf.Budget(),self.perf.sha256)
            collect.assert_not_called()

    def test_official_annotation_handles_compressed_names_and_call_edges(self):
        import shutil
        if shutil.which('callgrind_annotate') is None:self.skipTest('official annotator absent; no parser proof')
        path=self.path/'cg.out'
        path.write_text('''# callgrind format\nversion: 1\ncreator: callgrind-3.22\npid: 123\ncmd: synthetic\npositions: line\nevents: Ir\nsummary: 10\nob=(1) /synthetic/cli\nfl=(1) src/a.rs\nfn=(1) start\n1 7\ncfl=(2) src/b.rs\ncfn=(2) spin\ncalls=1 1\n1 3\nfl=(2)\nfn=(2)\n1 3\ntotals: 10\n''')
        proof=self.diag.annotate_call(['valgrind','--callgrind-out-file='+str(path)],10,self.path/'owned',self.perf.collect,self.perf.Budget(),self.perf.sha256)
        self.assertEqual(proof['total_ir'],10);self.assertEqual(proof['function_count'],2)
        self.assertEqual(proof['input_sha256'],hashlib.sha256(path.read_bytes()).hexdigest())

    def assert_preservation(self, root):
        # This committed contract works in checkout@v4's default shallow source.
        fixture = root / 'scripts/ci/fixtures/cortex_m_perf_preservation_393b5310.json'
        # Historical393 is immutable provenance, never relabelled as successor.
        # `scripts/perf/board_perf.py` grew reviewed onboarding waivers after
        # 393b5310; its digest is the current baseline, not the historical one.
        # Re-pinned 2026-11-11 after review of fadae7337..d543a46b (board_perf.py
        # a5e8f141 -> 28f2cc02) and 693a6ad6d..d543a46b (baselines.json 527cea1b ->
        # ca6f3003); historical393 function and workflow pins are unchanged.
        # Re-pinned again for board_perf.py 28f2cc02 -> de4b5af5: the only changes are
        # removing the byte-identical duplicate is_stale and is_regression definitions.
        self.assertEqual(hashlib.sha256(fixture.read_bytes()).hexdigest(), 'e32a7686541ec46b60a7fad661c19097a3a53010d87548a97be0415431da5291', 'historical393 fixture')
        manifest = json.loads(fixture.read_text())
        # Exact382034f4ec62bd66154f0675001bde3894a73c12 retains original393 collect AST.
        predecessor_collect_382 = '6649690b5fee77f69af0174dd3a8d1ba6472e09463f354b0cfd4ac6f9b395529'
        successor_collect_task6 = '8056ad23782ff91a69f8b0c822d3719628eae785a9feed48de2de806915afb7a'
        self.assertEqual(manifest['function_ast_sha256']['collect'], predecessor_collect_382)

        self.assertEqual(manifest['source_commit'], '393b53104f64b5e4abc31bc5a7148d56d9717093')
        paths = ('scripts/ci/cortex_m_perf_evidence.py', '.github/workflows/core-identity.yml',
                 'scripts/perf/board_perf.py', 'scripts/perf/baselines.json')
        names = ('collect', 'validate_identity', 'validate_records', 'validate_status', 'source_contract')
        self.assertEqual(set(manifest['source_sha256']), set(paths))
        self.assertEqual(set(manifest['function_ast_sha256']), set(names))
        for digest in (*manifest['source_sha256'].values(), *manifest['function_ast_sha256'].values()):
            self.assertRegex(digest, r'^[0-9a-f]{64}$')
        current=(root/'scripts/ci/cortex_m_perf_evidence.py').read_text()
        def functions(source):
            # Python 3.13 made ast.dump omit empty fields by default, which changes
            # every digest; show_empty=True reproduces the 3.12 dump the pins use.
            canonical={'show_empty':True} if sys.version_info>=(3,13) else {}
            return {n.name:ast.dump(n,include_attributes=False,**canonical) for n in ast.parse(source).body if isinstance(n,ast.FunctionDef)}
        current_functions=functions(current)
        for name in names:
            digest = hashlib.sha256(current_functions[name].encode()).hexdigest()
            expected = successor_collect_task6 if name == 'collect' else manifest['function_ast_sha256'][name]
            self.assertEqual(expected, digest, name)
        # Upstream's reviewed successor is separate from immutable historical393.
        # Reverse only its exact reviewed byte deltas, then prove the original
        # fork hashes again. A changed old metric/helper or stale-ELF fallback
        # cannot be admitted by merely replacing a current source digest.
        successor_path = root / 'scripts/ci/fixtures/cortex_m_perf_successor_10284b00.json'
        self.assertEqual(hashlib.sha256(successor_path.read_bytes()).hexdigest(),
                         '90ca8cce1181b7e30acfa06ad0f076abe66b5d1197ac17d595989dddb00acb23',
                         'reviewed upstream successor fixture')
        successor = json.loads(successor_path.read_text())
        self.assertEqual({'scripts/perf/board_perf.py', 'scripts/perf/baselines.json'},
                         {entry['path'] for entry in successor['source_transitions']})
        next_path = root / 'scripts/ci/fixtures/cortex_m_perf_successor_a4b097c0.json'
        self.assertEqual(hashlib.sha256(next_path.read_bytes()).hexdigest(),
                         'e8b5e6c80a21fce60b1f30d7e6a36aa87f054398c848c0432c5047fc2db0633d', 'reviewed a4b097c0 successor fixture')
        next_successor = json.loads(next_path.read_text())
        # Keep every historical pin immutable; admit only these reviewed typed
        # additions and restore the exact a4 predecessor before older checks.
        latest_path = root / 'scripts/ci/fixtures/cortex_m_perf_successor_7afe07eb.json'
        self.assertEqual(hashlib.sha256(latest_path.read_bytes()).hexdigest(),
                         'dd4633bf8568a2db5af512b0c8bbb6228671e36251eacd9c5f7103162b993913', 'reviewed 7afe07eb successor fixture')
        latest_successor = json.loads(latest_path.read_text())
        self.assertEqual({'scripts/perf/board_perf.py', 'scripts/perf/baselines.json'},
                         {entry['path'] for entry in latest_successor['source_transitions']})
        # The b2c3e197 sync adds only two upstream baseline references. Reverse
        # its exact insertions first; the f9ad21ad chain below then proves the
        # unchanged qualified state exactly as before.
        sync_inputs = reverse_b2c3e197_successor(root)
        # Full upstream sync adds policy only for newly introduced profiles and
        # one reference; reverse it before proving every qualified fork pin.
        sync_path = root / 'scripts/ci/fixtures/cortex_m_perf_successor_f9ad21ad.json'
        self.assertEqual('d7159ce13acac9335b923e0a298de6d75554c1107cdfbd13a3058f855d1a21d4',
                         hashlib.sha256(sync_path.read_bytes()).hexdigest(),
                         'reviewed f9ad21ad successor fixture')
        sync_successor = json.loads(sync_path.read_text())
        sync_predecessors = {}
        self.assertEqual({'scripts/perf/board_perf.py', 'scripts/perf/baselines.json'},
                         {entry['path'] for entry in sync_successor['source_transitions']})
        for entry in sync_successor['source_transitions']:
            path = entry['path']
            restored = sync_inputs.get(path, (root/path).read_text())
            self.assertEqual(entry['successor_sha256'], hashlib.sha256(restored.encode()).hexdigest(), path)
            for replacement in entry['replacements']:
                self.assertEqual(restored.count(replacement['after']), 1, path)
                restored = restored.replace(replacement['after'], replacement['before'], 1)
            self.assertEqual(entry['predecessor_sha256'], hashlib.sha256(restored.encode()).hexdigest(), path)
            sync_predecessors[path] = restored
        latest_predecessors = {}
        for entry in latest_successor['source_transitions']:
            path = entry['path']
            current_source = sync_predecessors[path]
            if path == 'scripts/perf/board_perf.py':
                # PR292 changes only the early-retirement error label. Admit
                # that exact successor, then prove every immutable predecessor
                # and all existing metric/floor/workflow contracts unchanged.
                self.assertEqual('e5c3ca2ebd6330030a11e44f9186e8e0d91aae2330d051b632add56a7c4b28df',
                                 hashlib.sha256(current_source.encode()).hexdigest(), path)
                fixed = 'f"{chip_label}: batched run was asked for {steps} steps but retired "'
                previous = 'f"{chip.stem}: batched run was asked for {steps} steps but retired "'
                self.assertEqual(current_source.count(fixed), 1, path)
                current_source = current_source.replace(fixed, previous, 1)
            self.assertEqual(entry['successor_sha256'], hashlib.sha256(current_source.encode()).hexdigest(), path)
            restored = current_source
            for replacement in entry['replacements']:
                self.assertEqual(restored.count(replacement['after']), 1, path)
                restored = restored.replace(replacement['after'], replacement['before'], 1)
            self.assertEqual(entry['predecessor_sha256'], hashlib.sha256(restored.encode()).hexdigest(), path)
            latest_predecessors[path] = restored
        predecessor_sources = {}
        for entry in next_successor['source_transitions']:
            path = entry['path']
            current_source = latest_predecessors[path]
            self.assertEqual(entry['successor_sha256'], hashlib.sha256(current_source.encode()).hexdigest(), path)
            restored = current_source
            for replacement in entry['replacements']:
                self.assertEqual(restored.count(replacement['after']), 1, path)
                restored = restored.replace(replacement['after'], replacement['before'], 1)
            self.assertEqual(entry['predecessor_sha256'], hashlib.sha256(restored.encode()).hexdigest(), path)
            predecessor_sources[path] = restored.encode()
        for entry in successor['source_transitions']:
            path = entry['path']
            self.assertEqual(manifest['source_sha256'][path], entry['predecessor_sha256'], path)
            successor_bytes = predecessor_sources[path]
            self.assertEqual(entry['successor_sha256'], hashlib.sha256(successor_bytes).hexdigest(), path)
            restored = successor_bytes.decode('utf-8')
            for replacement in entry['replacements']:
                self.assertEqual(restored.count(replacement['after']), 1, path)
                restored = restored.replace(replacement['after'], replacement['before'], 1)
            self.assertEqual(manifest['source_sha256'][path],
                             hashlib.sha256(restored.encode('utf-8')).hexdigest(), path)
        workflow=(root/'.github/workflows/core-identity.yml').read_text()
        # Permit only the reviewed opt-in input/env/argument routing. Reversing
        # those additions must reproduce every byte of the previous workflow.
        additions=(
            '      diagnose_cortex_m_common_fixtures:\n'
            '        description: "Optional perf only: preserve original ELF and common-input Callgrind diagnostics"\n'
            '        type: boolean\n        default: false\n',
            '          DIAGNOSE_COMMON_FIXTURES: ${{ inputs.diagnose_cortex_m_common_fixtures }}\n',
            '          diagnostic_args=()\n'
            '          case "${DIAGNOSE_COMMON_FIXTURES:-false}" in\n'
            '            false) ;;\n'
            '            true) diagnostic_args+=(--diagnose-common-fixtures) ;;\n'
            "            *) echo 'Invalid diagnostic toggle' >&2; exit 1 ;;\n"
            '          esac\n',
            ' "${diagnostic_args[@]}"',
        )
        raw_additions=(
            '      diagnose_cortex_m_raw_profiles:\n'
            '        description: "Optional common-fixture perf only: retain three original base L476 raw profiles"\n'
            '        type: boolean\n        default: false\n',
            '          DIAGNOSE_RAW_PROFILES: ${{ inputs.diagnose_cortex_m_raw_profiles }}\n',
            '          case "${DIAGNOSE_RAW_PROFILES:-false}" in\n'
            '            false) ;;\n'
            '            true)\n'
            '              if [ "${DIAGNOSE_COMMON_FIXTURES:-false}" != true ] || [ "$IDENTITY_SUITE" != cortex-m ]; then\n'
            "                echo 'Raw diagnosis requires common fixtures and Cortex-M' >&2; exit 1\n"
            '              fi\n'
            '              diagnostic_args+=(--diagnose-raw-l476-repeats) ;;\n'
            "            *) echo 'Invalid raw diagnostic toggle' >&2; exit 1 ;;\n"
            '          esac\n',
        )
        for addition in raw_additions:
            self.assertEqual(workflow.count(addition),1)
            workflow=workflow.replace(addition,'',1)
        # Upstream 6652bec971 (w1ne#2180, merged in the 0c4eaf14b6 sync) bounds
        # artifact retention: exactly one retention line before each of the
        # three named uploads, nothing else; 11993d5236 lowered it to 3 days.
        self.assertEqual(workflow.count(PERF_EVIDENCE_RETENTION[0]),1)
        workflow=workflow.replace(*PERF_EVIDENCE_RETENTION,1)
        for name in UPSTREAM_RETENTION_UPLOADS:
            self.assertEqual(workflow.count(RETENTION_LINE+name),1,name)
            workflow=workflow.replace(RETENTION_LINE+name,name,1)
        for addition in additions:
            self.assertEqual(workflow.count(addition),1)
            workflow=workflow.replace(addition,'',1)
        self.assertEqual(manifest['source_sha256']['.github/workflows/core-identity.yml'], hashlib.sha256(workflow.encode()).hexdigest(), 'workflow')
        self.assertIn('action="store_true"',current)
        self.assertIn('budget = Budget(5 * 1024 * 1024)',current)

    def test_bounded_argv_still_refuses_a_path_chip(self):
        # Near-miss for the str(chip) callers above: the guard must keep
        # refusing a non-string argument rather than coerce it.
        with self.assertRaisesRegex(ValueError,'oversized/invalid performance invocation arguments'):
            self.perf.bounded_argv(['valgrind','run','--chip',Path('configs/chips/stm32l476.yaml')])
        self.assertEqual(self.perf.bounded_argv(['valgrind','run','--chip','configs/chips/stm32l476.yaml'])[-1],'configs/chips/stm32l476.yaml')

    def test_defaults_workflow_tool_and_strict_guards_are_unchanged(self):
        self.assert_preservation(ROOT)

    def preservation_copy(self):
        import shutil
        cold = self.path / 'source-only'
        paths = ('scripts/ci/cortex_m_perf_evidence.py', '.github/workflows/core-identity.yml',
                 'scripts/perf/board_perf.py', 'scripts/perf/baselines.json',
                 'scripts/ci/fixtures/cortex_m_perf_preservation_393b5310.json',
                 'scripts/ci/fixtures/cortex_m_perf_successor_10284b00.json',
                 'scripts/ci/fixtures/cortex_m_perf_successor_a4b097c0.json',
                 'scripts/ci/fixtures/cortex_m_perf_successor_7afe07eb.json',
                 'scripts/ci/fixtures/cortex_m_perf_successor_f9ad21ad.json',
                 'scripts/ci/fixtures/cortex_m_perf_successor_b2c3e197.json',
                 RELOCK_E3FA50BB, SYNC_7A608457, STREAMING_5863BA67, STM32_2D395D00, SYNC_20A3A33F)
        for path in paths:
            target = cold / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, target)
        return cold

    def test_first_dec30_readings_preserve_every_existing_mode(self):
        before = json.loads(reverse_dec30_additions(ROOT))
        after = json.loads((ROOT / 'scripts/perf/baselines.json').read_bytes())
        added = json.loads((ROOT / SYNC_20A3A33F).read_bytes())['added_references']
        self.assertEqual(set(added), {'efr32mg22', 'mps3-an547', 'mps4-corstone320', 'stm32h755zit6', 'stm32l052r8h6', 'stm32n657x0'})
        self.assertTrue(before.keys().isdisjoint(added))
        self.assertEqual(after, {**before, **added})
        for modes in added.values():
            self.assertEqual(set(modes), {'step', 'batch'})
            self.assertGreater(modes['step'], modes['batch'])
            self.assertGreater(modes['batch'], 0)

    def test_dec30_rejects_relabelled_or_changed_readings(self):
        cold = self.preservation_copy()
        target = cold / 'scripts/perf/baselines.json'
        original = target.read_bytes()
        rows = json.loads(original)
        rows['stm32n657x0']['step'] += 1
        target.write_text(json.dumps(rows, indent=2) + '\n')
        with self.assertRaisesRegex(AssertionError, 'scripts/perf/baselines.json'):
            self.assert_preservation(cold)
        target.write_bytes(original)
        fixture = cold / SYNC_20A3A33F
        record = json.loads(fixture.read_bytes())
        record['head'] = '0' * 40
        fixture.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
        with self.assertRaisesRegex(AssertionError, '20a3a33f reference provenance'):
            self.assert_preservation(cold)

    def test_first_stm32_readings_preserve_every_existing_mode(self):
        before = json.loads(reverse_stm32_additions(ROOT))
        after = json.loads(reverse_dec30_additions(ROOT))
        added = json.loads((ROOT / STM32_2D395D00).read_bytes())['added_references']
        self.assertEqual(set(added), {'stm32h750zbt6', 'stm32l475vet6'})
        self.assertTrue(before.keys().isdisjoint(added))
        self.assertEqual(after, {**before, **added})
        for modes in added.values():
            self.assertEqual(set(modes), {'step', 'batch'})
            self.assertGreater(modes['step'], modes['batch'])
            self.assertGreater(modes['batch'], 0)

    def test_stm32_rejects_relabelled_or_changed_readings(self):
        cold = self.preservation_copy()
        target = cold / 'scripts/perf/baselines.json'
        original = target.read_bytes()
        rows = json.loads(original)
        rows['stm32h750zbt6']['step'] += 1
        target.write_text(json.dumps(rows, indent=2) + '\n')
        with self.assertRaisesRegex(AssertionError, 'scripts/perf/baselines.json'):
            self.assert_preservation(cold)
        target.write_bytes(original)
        fixture = cold / STM32_2D395D00
        record = json.loads(fixture.read_bytes())
        record['head'] = '0' * 40
        fixture.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
        with self.assertRaisesRegex(AssertionError, 'STM32 reference provenance'):
            self.assert_preservation(cold)

    def test_streaming_changes_only_retention_functions(self):
        def functions(text):
            return {n.name: ast.dump(n) for n in ast.parse(text).body if isinstance(n, ast.FunctionDef)}

        old = functions(reverse_streaming_retention(ROOT))
        new = functions((ROOT / 'scripts/perf/board_perf.py').read_text())
        self.assertEqual({'_retain_asset'}, new.keys() - old.keys())
        self.assertEqual({'retain_measurement'}, {key for key in old if old[key] != new[key]})

    def test_streaming_rejects_digest_bypass_and_relabelled_fixture(self):
        cold = self.preservation_copy()
        tool = cold / 'scripts/perf/board_perf.py'
        original = tool.read_text()
        changed = original.replace('if copied.hexdigest() != key:', 'if False:', 1)
        self.assertNotEqual(original, changed)
        tool.write_text(changed)
        with self.assertRaisesRegex(AssertionError, 'scripts/perf/board_perf.py'):
            self.assert_preservation(cold)
        tool.write_text(original)
        fixture = cold / STREAMING_5863BA67
        record = json.loads(fixture.read_text())
        record['commit'] = '0' * 40
        fixture.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
        with self.assertRaisesRegex(AssertionError, '5863ba67 retention provenance'):
            self.assert_preservation(cold)

    def test_preservation_accepts_source_checkout_without_historical_commit(self):
        cold = self.preservation_copy()
        subprocess.run(['git', 'init', '-q'], cwd=cold, check=True, capture_output=True)
        absent = subprocess.run(['git', 'cat-file', '-e', '393b53104f64b5e4abc31bc5a7148d56d9717093^{commit}'],
                                cwd=cold, capture_output=True)
        self.assertNotEqual(absent.returncode, 0)
        # The actual preservation check must perform no history/process reads.
        with mock.patch.object(subprocess, 'check_output', side_effect=AssertionError('history read')):
            self.assert_preservation(cold)

    def test_preservation_rejects_each_guard_tool_baseline_and_workflow_mutation(self):
        cold = self.preservation_copy()
        source = cold / 'scripts/ci/cortex_m_perf_evidence.py'
        original = source.read_text()
        for name in ('collect', 'validate_identity', 'validate_records', 'validate_status', 'source_contract'):
            with self.subTest(function=name):
                tree = ast.parse(original)
                function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
                function.body.insert(0, ast.parse('raise ValueError("unreviewed guard change")').body[0])
                source.write_text(ast.unparse(tree))
                with self.assertRaisesRegex(AssertionError, name):
                    self.assert_preservation(cold)
                source.write_text(original)
        for path in ('scripts/perf/board_perf.py', 'scripts/perf/baselines.json', '.github/workflows/core-identity.yml'):
            with self.subTest(path=path):
                target = cold / path
                original_bytes = target.read_bytes()
                target.write_bytes(original_bytes + b'\n# unreviewed contract change\n')
                with self.assertRaises(AssertionError):
                    self.assert_preservation(cold)
                target.write_bytes(original_bytes)
        self.assert_preservation(cold)

    def test_preservation_rejects_relabelled_successor_and_changed_existing_metric(self):
        cold = self.preservation_copy()
        receipt = cold / 'scripts/ci/fixtures/cortex_m_perf_successor_10284b00.json'
        original = receipt.read_bytes()
        record = json.loads(original)
        record['kind'] = 'new measured performance'
        receipt.write_text(json.dumps(record))
        with self.assertRaisesRegex(AssertionError, 'reviewed upstream successor fixture'):
            self.assert_preservation(cold)
        receipt.write_bytes(original)
        baseline = cold / 'scripts/perf/baselines.json'
        values = json.loads(baseline.read_text())
        key = next(k for k in values if k not in record['imported_upstream_baselines'])
        metric = next(iter(values[key]))
        values[key][metric] += 1
        baseline.write_text(json.dumps(values, indent=2) + '\n')
        with self.assertRaisesRegex(AssertionError, 'scripts/perf/baselines.json'):
            self.assert_preservation(cold)

    def test_preservation_rejects_relabelled_latest_successor(self):
        cold = self.preservation_copy()
        receipt = cold / 'scripts/ci/fixtures/cortex_m_perf_successor_7afe07eb.json'
        record = json.loads(receipt.read_text())
        record['kind'] = 'new measured performance'
        receipt.write_text(json.dumps(record))
        with self.assertRaisesRegex(AssertionError, 'reviewed 7afe07eb successor fixture'):
            self.assert_preservation(cold)

    def test_latest_successor_rejects_extra_entries_functions_and_noise_floor(self):
        cold = self.preservation_copy()
        self.assert_preservation(cold)
        source = cold / 'scripts/perf/board_perf.py'
        original = source.read_text()
        mutations = (
            original.replace('WAIVED: dict[str, str] = {', 'WAIVED: dict[str, str] = {\n    "unreviewed-chip": "unreviewed exception",', 1),
            original.replace('The CH32L103 model runs RV32IMAC', 'The CH32L103 model has changed its claim', 1),
            original.replace('BATCH_ABSOLUTE_NOISE_FLOOR = 0.5', 'BATCH_ABSOLUTE_NOISE_FLOOR = 500', 1),
            original.replace('return relative > REGRESSION_TOLERANCE and measured - baseline > absolute_floor', 'return False', 1),
        )
        for changed in mutations:
            self.assertNotEqual(changed, original)
            source.write_text(changed)
            with self.assertRaisesRegex(AssertionError, 'scripts/perf/board_perf.py'):
                self.assert_preservation(cold)
            source.write_text(original)
            self.assert_preservation(cold)
        baseline = cold / 'scripts/perf/baselines.json'
        saved = baseline.read_text()
        values = json.loads(saved)
        values['unreviewed-chip'] = {'batch': 999.0}
        baseline.write_text(json.dumps(values, indent=2) + '\n')
        with self.assertRaisesRegex(AssertionError, 'scripts/perf/baselines.json'):
            self.assert_preservation(cold)
        baseline.write_text(saved)
        self.assert_preservation(cold)

    def test_latest_successor_changes_only_new_chip_coverage_and_reference(self):
        receipt = ROOT / 'scripts/ci/fixtures/cortex_m_perf_successor_7afe07eb.json'
        record = json.loads(receipt.read_text())
        self.assertEqual(record['imported_upstream_waivers'], ['ch32l103c8t6', 'ch32x035c8t6'])
        self.assertEqual(set(record['imported_upstream_baselines']), {'at32f421g8u7'})
        # The e3fa50bb re-lock later lowered this reference; reverse it first.
        relock_inputs = reverse_relock_e3fa50bb(ROOT)
        for entry in record['source_transitions']:
            current = relock_inputs.get(entry['path'], (ROOT / entry['path']).read_text())
            before = current
            for replacement in entry['replacements']:
                before = before.replace(replacement['after'], replacement['before'], 1)
            if entry['path'].endswith('baselines.json'):
                old, new = json.loads(before), json.loads(current)
                self.assertEqual({k: new[k] for k in old}, old)
                self.assertEqual({k: v for k, v in new.items() if k not in old}, record['imported_upstream_baselines'])
            else:
                def parts(text):
                    tree = ast.parse(text)
                    flags = {'show_empty': True} if sys.version_info >= (3, 13) else {}
                    functions = {n.name: ast.dump(n, include_attributes=False, **flags) for n in tree.body if isinstance(n, ast.FunctionDef)}
                    waived = next(n.value for n in tree.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == 'WAIVED')
                    return functions, ast.literal_eval(waived)
                old_functions, old_waivers = parts(before)
                new_functions, new_waivers = parts(current)
                self.assertEqual(new_functions, old_functions)
                self.assertEqual({k: new_waivers[k] for k in old_waivers}, old_waivers)
                self.assertEqual(set(new_waivers) - set(old_waivers), set(record['imported_upstream_waivers']))
        self.assert_preservation(ROOT)

    def test_full_sync_successor_preserves_all_existing_metrics_and_helpers(self):
        record = json.loads((ROOT / 'scripts/ci/fixtures/cortex_m_perf_successor_f9ad21ad.json').read_text())
        self.assertEqual(record['imported_upstream_waivers'], ['esp32c2', 'esp32s2-arduino', 'mspm0g3507'])
        self.assertEqual(record['imported_upstream_baselines'], {'stm32h533re': {'batch': 1.2, 'step': 809.2}})
        sync_inputs = reverse_b2c3e197_successor(ROOT)
        for entry in record['source_transitions']:
            current = sync_inputs.get(entry['path'], (ROOT / entry['path']).read_text())
            previous = current
            for replacement in entry['replacements']:
                previous = previous.replace(replacement['after'], replacement['before'], 1)
            if entry['path'].endswith('baselines.json'):
                old, new = json.loads(previous), json.loads(current)
                self.assertEqual({k: new[k] for k in old}, old)
                self.assertEqual({k: v for k, v in new.items() if k not in old}, record['imported_upstream_baselines'])
            else:
                def parts(source):
                    tree = ast.parse(source)
                    flags = {'show_empty': True} if sys.version_info >= (3, 13) else {}
                    functions = {n.name: ast.dump(n, include_attributes=False, **flags) for n in tree.body if isinstance(n, ast.FunctionDef)}
                    waived = next(n.value for n in tree.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == 'WAIVED')
                    return functions, ast.literal_eval(waived)
                old_functions, old_waivers = parts(previous)
                new_functions, new_waivers = parts(current)
                self.assertEqual(new_functions, old_functions)
                self.assertEqual({k: new_waivers[k] for k in old_waivers}, old_waivers)
                self.assertEqual(set(new_waivers) - set(old_waivers), set(record['imported_upstream_waivers']))
        self.assert_preservation(ROOT)

    def test_full_sync_successor_rejects_relabelled_provenance(self):
        cold = self.preservation_copy()
        path = cold / 'scripts/ci/fixtures/cortex_m_perf_successor_f9ad21ad.json'
        record = json.loads(path.read_text())
        record['kind'] = 'new measured performance'
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(AssertionError, 'reviewed f9ad21ad successor fixture'):
            self.assert_preservation(cold)

    def test_b2c3e197_sync_successor_adds_only_two_upstream_references(self):
        record = json.loads((ROOT / 'scripts/ci/fixtures/cortex_m_perf_successor_b2c3e197.json').read_text())
        self.assertEqual(record['imported_upstream_waivers'], [])
        self.assertEqual(record['imported_upstream_baselines'],
                         {'stm32h753zi': {'batch': 1.3, 'step': 860.6},
                          'stm32l031k6': {'batch': 1.3, 'step': 863.2}})
        self.assertEqual(['scripts/perf/baselines.json'], [e['path'] for e in record['source_transitions']])
        current = reverse_relock_e3fa50bb(ROOT)['scripts/perf/baselines.json']
        previous = reverse_b2c3e197_successor(ROOT)['scripts/perf/baselines.json']
        old, new = json.loads(previous), json.loads(current)
        self.assertEqual({k: new[k] for k in old}, old)
        self.assertEqual({k: v for k, v in new.items() if k not in old}, record['imported_upstream_baselines'])
        self.assert_preservation(ROOT)

    def test_b2c3e197_sync_successor_rejects_relabelled_provenance(self):
        cold = self.preservation_copy()
        path = cold / 'scripts/ci/fixtures/cortex_m_perf_successor_b2c3e197.json'
        record = json.loads(path.read_text())
        record['kind'] = 'new measured performance'
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(AssertionError, 'reviewed b2c3e197 successor fixture'):
            self.assert_preservation(cold)

    def test_b2c3e197_sync_successor_rejects_a_changed_existing_baseline(self):
        cold = self.preservation_copy()
        path = cold / 'scripts/perf/baselines.json'
        text = path.read_text()
        self.assertEqual(text.count('"step": 679.6'), 1)
        path.write_text(text.replace('"step": 679.6', '"step": 999.9', 1))
        with self.assertRaises(AssertionError):
            self.assert_preservation(cold)

    def test_e3fa50bb_relock_only_lowers_rows_ci_flagged_stale(self):
        record = json.loads((ROOT / RELOCK_E3FA50BB).read_text())
        self.assertEqual(record['measurement']['measured_commit'], 'ca2f9acc20dcf1f915e59b5af6c670f3164277f1')
        self.assertEqual(record['measurement']['measured_tree'], '8d8283390f2eeebe06d5cd8873f1d4f822fc4532')
        rows = [(b, m) for b, modes in record['relocked'].items() for m in modes]
        self.assertEqual(len(rows), 115)
        self.assertEqual(record['relocked']['rp2040']['step'], {'baseline': 905.9, 'measured': 679.6})
        previous = json.loads(reverse_relock_e3fa50bb(ROOT)['scripts/perf/baselines.json'])
        current = json.loads(reverse_7a608457_successor(ROOT)['scripts/perf/baselines.json'])
        for board, modes in current.items():
            for mode, value in modes.items():
                if (board, mode) in rows:
                    self.assertLess(value, previous[board][mode])
                else:
                    self.assertEqual(value, previous[board][mode])
        self.assert_preservation(ROOT)

    def test_e3fa50bb_relock_rejects_relabelled_provenance(self):
        cold = self.preservation_copy()
        path = cold / RELOCK_E3FA50BB
        record = json.loads(path.read_text())
        record['kind'] = 'new measured performance'
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(AssertionError, 'reviewed e3fa50bb re-lock fixture'):
            self.assert_preservation(cold)

    def test_e3fa50bb_relock_rejects_a_raised_or_unflagged_row(self):
        relocked = json.loads((ROOT / RELOCK_E3FA50BB).read_text())['relocked']
        def raise_pico(data):
            data['rp2040']['step'] = 905.9
        def lower_unflagged(data):
            board, mode = next((b, m) for b, modes in data.items() for m in modes
                               if m not in relocked.get(b, {}))
            data[board][mode] = round(data[board][mode] * 0.5, 1)
        for tamper in (raise_pico, lower_unflagged):
            cold = self.preservation_copy()
            path = cold / 'scripts/perf/baselines.json'
            data = json.loads(path.read_text())
            tamper(data)
            path.write_text(json.dumps(data, indent=2) + '\n')
            with self.assertRaises(AssertionError):
                self.assert_preservation(cold)

    def test_preservation_rejects_a_changed_or_extra_retention_line(self):
        cold = self.preservation_copy()
        target = cold / '.github/workflows/core-identity.yml'
        original = target.read_text()
        name = UPSTREAM_RETENTION_UPLOADS[0]
        for tampered in (original.replace(RETENTION_LINE + name, RETENTION_LINE.replace('2', '20') + name, 1),
                         original.replace(RETENTION_LINE + name, RETENTION_LINE + RETENTION_LINE + name, 1)):
            with self.subTest(tampered=tampered != original):
                self.assertNotEqual(tampered, original)
                target.write_text(tampered)
                with self.assertRaises(AssertionError):
                    self.assert_preservation(cold)
        target.write_text(original)
        self.assert_preservation(cold)

    def test_preservation_rejects_relabelled_historical_collector_fixture(self):
        cold = self.preservation_copy()
        fixture = cold / 'scripts/ci/fixtures/cortex_m_perf_preservation_393b5310.json'
        manifest = json.loads(fixture.read_text())
        manifest['function_ast_sha256']['collect'] = '0' * 64
        fixture.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(AssertionError, 'historical393 fixture'):
            self.assert_preservation(cold)

    def test_real_optional_wrapper_completes_all_48_with_common_inputs(self):
        import shutil
        if shutil.which('callgrind_annotate') is None:self.skipTest('official annotator absent; no complete route proof')
        from test_cortex_m_perf_evidence import PerformanceControls
        fixture=PerformanceControls();fixture.path=self.path
        sources,binpath=fixture.synthetic_sources()
        identity=fixture.identity()
        for side,(source,_) in sources.items():
            tool=source/'scripts/perf/board_perf.py'
            text=tool.read_text().replace('import os,re,subprocess,sys,json','import os,re,subprocess,sys,json,tempfile')
            text=text.replace('def main():','''def build_fixtures(names):
    assert names=={'nrf','stm32'}
    with Path('original-builder-called').open('a') as marker:marker.write('built\\n')
    return {name:Path.cwd()/('perf-spin-'+name) for name in names},{}
def discover_chips():return {}
def plan_coverage(_):return {'nrf52840':'nrf','stm32f405':'stm32','stm32l476':'stm32'},{}
def fixture_origins(name):return (0 if name=='nrf' else 0x08000000,0x20000000)
def main():''')
            text=text.replace("measured={}\n","measured={}\n    firmware,_=build_fixtures({'nrf','stm32'})\n")
            text=text.replace("'fixture.elf'","str(firmware['nrf' if board=='nrf52840' else 'stm32'])")
            text=text.replace("subprocess.run(cmd,capture_output=True,text=True,env=env)","with tempfile.TemporaryDirectory() as temp:\n                        cmd[1:1]=['--tool=callgrind','--callgrind-out-file='+temp+'/cg.out','--cache-sim=no','--branch-sim=no']\n                        subprocess.run(cmd,capture_output=True,text=True,env=env)")
            tool.write_text(text)
            (source/'Cargo.toml').write_text('[workspace]\n')
            for name,address in (('nrf',0),('stm32',0x08000000)):
                (source/('perf-spin-'+name)).write_bytes(elf_bytes(side.encode(),address=address))
            subprocess.run(['git','add','.'],cwd=source,check=True,capture_output=True)
            subprocess.run(['git','-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','core.hooksPath=/dev/null','-c','commit.gpgsign=false','commit','-qm','diagnostic fixture'],cwd=source,check=True,capture_output=True)
            sha=subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,text=True).strip()
            sources[side]=(source,sha);(identity/f'identity-{side}/sha').write_text(sha)
        producer=binpath/'valgrind'
        producer.write_text(producer.read_text()+'''
from pathlib import Path
ir=count*(2 if batch else 100)+1000
file=Path(next(a.split('=',1)[1] for a in sys.argv if a.startswith('--callgrind-out-file=')))
file.write_text('version: 1\\npositions: line\\nevents: Ir\\nsummary: '+str(ir)+'\\nfl=fixture.rs\\nfn=loop\\n1 '+str(ir-1000)+'\\nfn=startup\\n1 1000\\ntotals: '+str(ir)+'\\n')
''')
        args=types.SimpleNamespace(base_dir=str(sources['base'][0]),head_dir=str(sources['head'][0]),base_sha=sources['base'][1],head_sha=sources['head'][1],identity_dir=str(identity),steps='5000000 40000000',suite='cortex-m',output=str(self.path/'evidence'),diagnose_common_fixtures=True)
        before=(sys.argv[:],os.getcwd(),dict(os.environ))
        with mock.patch.dict(os.environ,PATH=str(binpath)+os.pathsep+os.environ['PATH']):
            self.assertEqual(self.perf.qualify(args),0)
        self.assertEqual((sys.argv,os.getcwd(),dict(os.environ)),before)
        evidence=json.loads((self.path/'evidence/qualification.json').read_text())
        self.assertEqual(len(evidence['raw_invocations']),48)
        annotations=[r for r in evidence['raw_invocations'] if 'callgrind_annotation' in r]
        self.assertEqual(len(annotations),12)
        self.assertEqual(sum(p.stat().st_size for p in (self.path/'evidence').rglob('*') if p.is_file())<8*1024*1024,True)
        for side,(source,_) in sources.items():
            self.assertEqual((source/'original-builder-called').read_text(),'built\n')
        for row in evidence['raw_invocations']:
            self.assertEqual(row['fixture_sha256'],row['fixture_before_sha256'])
            self.assertEqual(row['fixture_sha256'],row['fixture_after_sha256'])
            self.assertTrue(Path(row['argv'][row['argv'].index('--firmware')+1]).is_relative_to(self.path/'evidence/fixtures/common'))


if __name__ == '__main__':
    unittest.main()
