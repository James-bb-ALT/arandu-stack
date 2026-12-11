import sys
from pathlib import Path
import unittest

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
from lexical import AranduLexicalResolver


class TestPublicResolver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r=AranduLexicalResolver(HERE/'tests'/'fixture_inventory.json', HERE/'resources')

    def full(self, text):
        return self.r.apply(text, 'full')['text']

    def test_basic_ptbr_corrections(self):
        self.assertIn('TV da sala', self.full('liga a teve da sala'))
        self.assertIn('ventilador', self.full('desligua o ventulador').casefold())
        self.assertIn('luz do quarto', self.full('liga nos de quarto').casefold())

    def test_cancel_english_loanword_becomes_cancela(self):
        # Tarefa painel #4 (2026-12-08): o ASR às vezes emite "cancel" em
        # vez de "cancela"/"cancelar"; o corretor normaliza para "cancela".
        self.assertEqual(self.full('cancel'), 'cancela')
        self.assertIn('cancela', self.full('a tv ta tocando e cancel'))

    def test_lava_lamp_and_dedup(self):
        self.assertEqual(self.full('liga lava lemp').casefold(), 'liga Lava Lamp'.casefold())
        self.assertEqual(self.full('desliga Lava Lamp lava lpe').casefold(), 'desliga Lava Lamp'.casefold())
        self.assertNotIn('Lava Lamp', self.full('liga lava-louças'))

    def test_unresolved_fragment_survives(self):
        self.assertIn('arcon', self.full('desliga o arcon').casefold())

    def test_long_stream(self):
        out=self.full('liga teve da sala desliga ventlador de rafael')
        self.assertIn('TV da sala'.casefold(), out.casefold())
        self.assertIn('ventilador de Rafael'.casefold(), out.casefold())

    def test_split_action_verbs_rejoined(self):
        # Auditoria do corretor, 2026-12-07 (tarefa painel #1): o ASR parte
        # verbos de ação ("desliga" -> "desde liga") e nenhuma camada os
        # rejuntava — o rescue inferia o verbo e deixava o resto
        # ("desliga liga a luz"). A junção só acontece em posição de
        # comando e com alvo.
        for raw, expected in (
                ('desde liga a luz', 'desliga a luz'),
                ('desde liga o ventilador', 'desliga o ventilador'),
                ('desde ligar a tv', 'desligar a tv'),
                ('desde ligue a luz do quarto', 'desligue a luz do quarto'),
                ('des liga a luz', 'desliga a luz'),
                ('desli ga a luz', 'desliga a luz'),
                ('a acende a luz', 'acende a luz'),
                ('acen de a luz', 'acende a luz'),
                ('a paga a luz', 'apaga a luz'),
                ('apa ga a luz', 'apaga a luz'),
                ('a cender a luz', 'acender a luz'),
                ('a pagar a luz', 'apagar a luz'),
                ('li ga o ventilador', 'liga o ventilador'),
                ('au menta o volume', 'aumenta o volume'),
                ('di minui o volume', 'diminui o volume'),
                ('a bre a porta', 'abre a porta'),
                ('fe cha a porta', 'fecha a porta'),
                ('des trava a porta', 'destrava a porta'),
                ('tra va a porta', 'trava a porta'),
                ('não desde liga a luz', 'não desliga a luz'),
                ('liga a tv e desde liga o ventilador', 'liga a tv e desliga o ventilador'),
                ('liga a te ve da sala', 'liga a TV da sala'),
                ('liga a te ve', 'liga a TV'),
                ('desliga a te ve', 'desliga a TV'),
                ('desliga liga a luz', 'desliga a luz'),
                ('liga liga a luz', 'liga a luz')):
            with self.subTest(raw=raw):
                self.assertEqual(self.full(raw).casefold(), expected.casefold())

    def test_split_repair_never_rewrites_free_speech(self):
        for text in ('desde ontem não vejo tv', 'a luz está ligada desde as oito',
                     'a paga mensal está atrasada', 'a liga metálica está quente',
                     'liga desliga', 'liga desliga a luz'):
            with self.subTest(text=text):
                self.assertEqual(self.full(text).casefold(), text.casefold())


if __name__ == '__main__':
    unittest.main()
