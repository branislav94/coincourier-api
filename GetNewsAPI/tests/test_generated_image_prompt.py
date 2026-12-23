'''Check editorial subjects shared by the image generators without requesting images.'''
import unittest

from publishing.wordpress.publisher import build_image_prompt


class GeneratedImagePromptTests(unittest.TestCase):
    '''Exercise DEV headlines with distracting tags and no model calls.'''

    def test_security_incidents_use_the_affected_system(self) -> None:
        '''Neither a bank cyber incident nor a subscription leak implies stolen crypto.'''
        for title, subject, detail in (
            ('ECB Warns on Doubling Bank Cyber Incidents', 'bank vault', 'digital shield'),
            ('Central Bank Reports Cyberattacks', 'bank vault', 'padlock'),
            ('Casa Reports Breach of Customer Subscription Data', 'customer records', 'broken padlock'),
        ):
            with self.subTest(title=title):
                prompt = build_image_prompt(title, '#btc,#eth,#price').lower()
                self.assertIn(subject, prompt)
                self.assertIn(detail, prompt)
                self.assertNotRegex(prompt, r'coin|token|wallet|blockchain')

    def test_ether_treasury_has_a_recognizable_asset(self) -> None:
        '''A standalone abstract crystal does not convey corporate Ether holdings.'''
        for title in (
            'Bitmine Immersion Technologies Reports 5% of Stated Ether Supply',
            'BitMine increases Ethereum treasury holdings',
        ):
            with self.subTest(title=title):
                prompt = build_image_prompt(title, '#bitcoin,#price').lower()
                self.assertIn('digital asset vault', prompt)
                self.assertIn('silver coin', prompt)
                self.assertIn('ether', prompt)
                self.assertNotIn('b-like', prompt)

    def test_legal_event_combines_law_and_the_reported_asset(self) -> None:
        '''The headline determines the asset even when tags favor a competitor.'''
        prompt = build_image_prompt('Japan forbids BTC transfers', '#ethereum').lower()
        self.assertIn('scales of justice', prompt)
        self.assertIn('gold coin', prompt)
        self.assertNotIn('ether', prompt)

    def test_market_threshold_and_treasury_department_are_not_security_events(self) -> None:
        '''A price breach or government bond sale should retain its financial subject.'''
        price = build_image_prompt('Data shows Bitcoin breaches $100,000', '#price').lower()
        self.assertIn('gold coin', price)
        self.assertNotIn('customer records', price)
        treasury = build_image_prompt('US Treasury reports bond sales', '#btc').lower()
        self.assertIn('financial ledger', treasury)
        self.assertNotIn('coin', treasury)

    def test_tags_cannot_introduce_a_competing_asset_or_a_price_display(self) -> None:
        '''Retain concrete subjects and crop instructions across style variations.'''
        for title in ('Solana price rises', 'Market outlook', 'DeFi activity increases'):
            with self.subTest(title=title):
                prompt = build_image_prompt(title + ' UNTRUSTED', '#btc,#price,#untrusted').lower()
                self.assertIn('coin', prompt)
                self.assertNotRegex(prompt, r'untrusted|b-like|candlestick|dashboard|ticker')
                self.assertIn('thumbnail size', prompt)
                self.assertIn('16:9 center crop', prompt)
                self.assertIn('omit unrelated objects, flags', prompt)
                self.assertIn('no logos', prompt)
