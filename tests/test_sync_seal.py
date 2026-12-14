"""The addon's line hash (Raw.hash) and the helper's must give the same seal."""
import random
import unittest

__import__('_setup')  # this repository and the addon's test helpers on the path
from acxscan import _hash
from test_addon import runtime


class SealTests(unittest.TestCase):
    def test_the_line_hash_is_the_helpers_byte_by_byte_hash(self):
        """R.hash takes four bytes a step (a third of the reading time was hashing byte by byte):
        the helper and the data repository must still get the same seal."""
        hash_ = runtime().eval('AuctionCodex.Raw.hash')
        rnd = random.Random(3)
        texts = ['', 'a', 'ab', 'abc', 'abcd', 'abcde', '2589,20,123456,100,0,3,0,c,', 'é' * 7]
        texts += [''.join(chr(rnd.randint(32, 126)) for _ in range(rnd.randint(0, 90))) for _ in range(500)]
        for text in texts:
            self.assertEqual(hash_(text), _hash(text.encode('utf-8')), text)


if __name__ == '__main__':
    unittest.main()
