# Line readings can carry word breaks absent from timed syllables.
import unittest

from editor import model


class RomanizationTests(unittest.TestCase):
    def test_word_break_survives_ttml_round_trip(self):
        doc = model.from_text('君 歌')
        lead = doc.lines[0].lead
        for i, syl in enumerate(lead.syls):
            syl.roman = ('kimi', 'uta')[i]
            syl.part = i == 0
            syl.start, syl.end = float(i), float(i + 1)
        lead.roman = 'kimi uta'
        self.assertEqual(lead.roman_text_of_syls(), 'kimiuta')

        imported = model.from_ttml(model.to_ttml(doc))
        self.assertEqual(imported.lines[0].lead.roman_text(), 'kimi uta')
        reopened = model.from_ttml(model.to_ttml(imported))
        self.assertEqual(reopened.lines[0].lead.roman_text(), 'kimi uta')
        self.assertEqual([s.roman for s in reopened.lines[0].lead.syls], ['kimi', 'uta'])
