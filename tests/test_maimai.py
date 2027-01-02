"""Use synthetic inputs only. Run with python -m unittest discover -s tests."""
from dataclasses import replace
from fractions import Fraction
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave
from zipfile import ZipFile

from rhythm_parser.chart.editing import edit_note, hydrate, layout, save_note_rows
from rhythm_parser.chart.rhythm import revision
from rhythm_parser.chart.timing import read_timing
from rhythm_parser.config import Config
from rhythm_parser.games.maimai import mai, simai
from rhythm_parser.render.audio import playback_hits
from rhythm_parser.render.composition import source_first_note
from rhythm_parser.workbench import cache, note_display
from rhythm_parser.workbench.artifacts import output_status
from rhythm_parser.workbench.chart_import import import_maimai
from rhythm_parser.workbench.jobs import selection
from rhythm_parser.workbench.pipeline import execute_action, plan
from rhythm_parser.workbench.preview import build_preview
from rhythm_parser.workbench.web import Handler


CHART = """&title=Test
&shortid=10234
&first=0.25
&inote_2=(120){4},,,E
&lv_5=12
&inote_5=(120){16},1/5,2,3-6[4:1],(180){8},4,5,E
&lv_6=13+
&inote_6=(180){20},1b,2x/C,3,4h[8:1],E
"""


def pack(*songs):
    track = BytesIO()
    with wave.open(track, 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', 'NONE'))
        wav.writeframes(bytes(32000))
    result = BytesIO()
    with ZipFile(result, 'w') as archive:
        for folder, text in songs:
            archive.writestr(folder+'maidata.txt', text.encode('utf-8-sig'))
            archive.writestr(folder+'track.wav', track.getvalue())
    result.seek(0)
    return result


class SimaiTest(unittest.TestCase):
    def test_slide_paths_and_holds(self):
        data = dict(inote_5='(120){8}1-4[2:1##8:1]*-6[0.2##0.4],2h[180#4:1],Chf[4:1],E')
        _, _, groups = simai.parse(data, 5)
        head, a, b = groups[0]['notes']
        self.assertTrue(head.is_star)
        self.assertEqual((a.wait, a.duration_sec), (1, 1.25))
        self.assertEqual((b.wait, b.duration_sec), (.2, .6))
        self.assertAlmostEqual(groups[1]['notes'][0].duration_sec, 1/3)
        touch = groups[2]['notes'][0]
        self.assertTrue(touch.firework)
        self.assertEqual((touch.note_type, touch.duration_sec), ('touch_hold', .5))

    def test_five_ms_is_inclusive_and_not_transitive(self):
        _, _, groups = simai.parse({'inote_5': '(120){#0.005}1,2,3,4,E'}, 5)
        self.assertEqual([[n.key for n in g['notes']] for g in groups], [['1', '2'], ['3', '4']])

    def test_difficulty_labels(self):
        data = simai.fields(CHART)
        self.assertEqual(simai.slots(data), [5, 6])
        self.assertEqual(simai.kind(data), 'DX')
        self.assertEqual(simai.kind(dict(data, shortid='234')), 'SD')
        self.assertEqual(simai.kind(dict(data, genreid='107')), '宴')
        self.assertEqual([simai.label(n, [5, 6], '宴') for n in (5, 6)], ['左侧', '右侧'])
        self.assertEqual(simai.label(6, [6], '宴'), '宴谱')

    def test_reject_invalid_timing(self):
        for token in ('(0)1', '{0}1', '2h[0:1]', '1-5', '1-5[0.2##-1]', '127Z'):
            with self.subTest(token=token), self.assertRaises(ValueError):
                simai.parse({'inote_5': token}, 5)


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'config.txt').write_text('folder=unused\nchart=2\n', encoding='utf-8')
        result, = import_maimai(self.root, pack(('', CHART)))
        self.assertEqual(result, {'folder': 'Test [DX]', 'charts': [5, 6]})
        self.c = Config(self.root, result['folder'], 5, source='maimai', show_multi=1)
        self.directory = self.c.chart_dir

    def test_import_and_scoping(self):
        item = Handler._chart_summary(self.directory, self.c, detail=True)
        self.assertEqual(item['default_chart'], 5)
        self.assertIn('13+', item['labels'][6])
        self.assertEqual(item['sources'], {'5': 'maimai', '6': 'maimai'})
        for source, chart in [('phi', 5), ('maimai', 4), ('maimai', 7)]:
            with self.assertRaises(ValueError):
                selection(self.root, dict(folder=self.c.folder, source=source, chart=chart))
        songs = import_maimai(self.root, pack(('a/', CHART), ('b/', CHART), ('../bad/', CHART)))
        self.assertEqual([s['folder'] for s in songs], ['Test [DX]-2', 'Test [DX]-3'])
        before = set(self.directory.parent.iterdir())
        with self.assertRaises(ValueError):
            import_maimai(self.root, pack(('ok/', CHART), ('bad/', '&title=Empty')))
        self.assertEqual(before, set(self.directory.parent.iterdir()))
        other = self.directory.parent / 'Other'
        other.mkdir()
        for d in (other, self.directory):
            (d / 'output_5.mp4').touch()
        inventory = {d['folder']: d['files'] for d in cache.inventory(self.root)['folders']}
        self.assertFalse(inventory['Other'])
        self.assertEqual(inventory[self.c.folder][0]['name'], 'output_5.mp4')

    def test_preview_audio_and_alignment(self):
        for step in ('prepare', 'analyze'):
            execute_action(self.c, step, {})
        self.assertEqual(json.loads(self.c.rhythm_path.read_text()), ['16', '16', '8.', '8', '-'])
        self.assertEqual([action for _, action in plan('maimai', 'video')], ['audio', 'video'])
        self.assertEqual(len(playback_hits(self.c)), 5)
        self.assertEqual(playback_hits(replace(self.c, offset=25))[0], (350, 'click'))
        self.assertEqual(source_first_note(self.root, self.directory, 5, 'maimai'), .375)
        (self.root/'assets').mkdir()
        for name in ('note-anchors.json', 'note-glyphs.json'):
            shutil.copyfile(Path(__file__).resolve().parents[1]/'assets'/name, self.root/'assets'/name)
        with patch('rhythm_parser.render.media.audio_duration', return_value=2):
            data = build_preview(self.root, self.directory, 5, dict(source='maimai'), interactive_notes=True)
        self.assertEqual(data['editor_notes'][0]['ring'], 1 | 16)
        self.assertAlmostEqual(data['editor_notes'][3]['source_ms'], 916+2/3)
        self.assertLess(max(abs(n['delta_ms']) for n in data['editor_notes']), .001)
        json.dumps(data, allow_nan=False)

    def test_negative_first_and_headless_slides(self):
        c = self.c
        c.original_path.write_text('&first=-0.125\n&inote_5=(120){4},1,2?-5[4:1],3!-7[4:1],4,E',
                                   encoding='utf-8')
        execute_action(c, 'rebuild_source', {})
        self.assertEqual(playback_hits(c), [(375, 'click'), (1875, 'click')])
        self.assertEqual(source_first_note(self.root, self.directory, 5, 'maimai'), .375)
        self.assertEqual([len(mai.presses(e)) for e in mai.read(c.processed_path)['events']], [1, 0, 0, 1])

    def test_only_modified_difficulty_becomes_stale(self):
        for n in (5, 6):
            execute_action(replace(self.c, chart=n), 'rebuild_source', {})
        path = self.c.original_path
        path.write_text(CHART.replace('1b,', '5b,'), encoding='utf-8')
        stamp = path.stat().st_mtime_ns + 2_000_000_000
        os.utime(path, ns=(stamp, stamp))
        for n, expected in ((5, 'current'), (6, 'stale')):
            steps, _ = output_status(self.directory, n, 'maimai', replace(self.c, chart=n))
            self.assertEqual((steps['prepare'], steps['analyze']), (expected, expected))

    def test_difficulty_and_markers(self):
        white = replace(self.c, chart=6)
        execute_action(white, 'rebuild_source', {})
        events = mai.read(white.processed_path)['events']
        self.assertEqual([mai.ring(e) & 15 for e in events], [4, 9, 0, 0])
        self.assertEqual(json.loads(white.rhythm_path.read_text()), ['20', '20', '20', '-'])
        self.assertFalse(self.c.processed_path.exists())
        self.assertEqual(replace(self.c, show_break=0, show_sweep=0).ring_mask, 9)
        self.assertEqual(replace(self.c, source='phi', show_flick=1).ring_mask, 3)
        self.assertEqual(replace(self.c, source='arcaea', show_flick=1).ring_mask, 1)

    def test_edit_restore_and_stale_revision(self):
        c = self.c
        execute_action(c, 'rebuild_source', {})
        key = 'mai:5:3/4'
        row = dict(index=2, source_id=key)
        payload = dict(revision=revision(c.rhythm_path), rows=[dict(row, solid=False)])
        save_note_rows(c, payload)
        with self.assertRaises(ValueError):
            save_note_rows(c, payload)
        note_display.save(c, [dict(row, overrides={'sweep': True})])
        edit_note(c, dict(row, revision=revision(c.rhythm_path), selected=False))
        self.assertEqual(len(playback_hits(c)), 4)
        edit_note(c, dict(id=key, revision=revision(c.rhythm_path), selected=True), candidate=True)
        entries, _ = hydrate(c, read_timing(c.timing_path))
        self.assertEqual(entries[2]['source_id'], key)
        self.assertEqual(entries[2]['value'], '8.!')
        note_display.apply_to_notes(c, [row])
        self.assertTrue(row['display_override']['sweep'])
        self.assertEqual(c.original_path.read_text(encoding='utf-8-sig'), CHART)

    def test_slow_section_and_fractional_tempo_changes(self):
        c = self.c
        c.original_path.write_text('&inote_5=(173){20},1,2,(10)3,(173)4,5,E', encoding='utf-8')
        execute_action(c, 'rebuild_source', {})
        doc = read_timing(c.timing_path)
        self.assertEqual(len(doc.timeline(c).events), 3)
        self.assertEqual(len(doc.timeline(replace(c, source='phi')).events), 2)
        entries, _ = hydrate(c, doc)
        for entry, beat in zip(entries, layout(c, doc, entries)):
            self.assertAlmostEqual(doc.timeline(c).ms_at_beat(beat), entry['source_ms'], places=4)
        self.assertEqual(Fraction(mai.read(c.processed_path)['events'][0]['beat']), Fraction(1, 5))

    def test_rebuild_keeps_meter_and_rolls_back_on_failure(self):
        c = self.c
        execute_action(c, 'rebuild_source', {})
        custom = c.timing_path.read_text().replace('120,4', '120,3')
        c.timing_path.write_text(custom)
        c.original_path.write_text(CHART.replace('1b,', '5b,'), encoding='utf-8')
        self.assertTrue(mai.read(c.processed_path))
        execute_action(c, 'rebuild_source', {})
        self.assertIn('120,3', c.timing_path.read_text())
        old = {p: p.read_bytes() for p in (c.processed_path, c.timing_path, c.rhythm_path, self.directory/'config.txt')}
        c.original_path.write_text(CHART.replace('1/5', '1/7'), encoding='utf-8')
        with self.assertRaises(ValueError):
            execute_action(c, 'analyze', {})
        with patch('rhythm_parser.chart.analysis.commit_analysis', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                execute_action(c, 'rebuild_source', {})
        self.assertEqual(old, {p: p.read_bytes() for p in old})
