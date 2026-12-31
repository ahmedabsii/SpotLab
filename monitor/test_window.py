import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from audit import Audit
from listener import connect
from replay_window import prepare
from test_paper import msg
from test_tickets import A


class Window(unittest.IsolatedAsyncioTestCase):
    async def test_window_boundaries(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table tracked(peer,code,active)")
        db.execute("insert into tracked values(123,8,1)")
        end = 1800000000
        start = end - 864000

        class Source:
            async def iter_dialogs(self):
                yield SimpleNamespace(id=123, entity=123)

            async def iter_messages(self, peer, limit):
                assert limit is None
                for stamp in [end, end - 1, start, start - 1]:
                    post = msg(A)
                    post.date = datetime.fromtimestamp(stamp, timezone.utc)
                    post.media = None
                    yield post

        sample = await Audit().window(
            SimpleNamespace(db=db, client=Source(), active={123}), 8, end
        )
        self.assertEqual([p["stamp"] for p in sample["posts"]], [end - 1, start])

    def test_no_duplicates_or_undated_forwards(self):
        sample = dict(
            start=0,
            end=864000,
            posts=[
                dict(
                    text=A.replace("BTC", "DEMO" + str(i)),
                    stamp=100,
                    album=False,
                    gate="original",
                )
                for i in range(5)
            ],
        )
        ids = [1, 2, 3, 4, 5]
        self.assertEqual(len(prepare(sample, ids)), 5)
        with self.assertRaises(ValueError):
            prepare(sample, [1] * 5)
        sample["posts"][0].update(gate="forward", supported=True, delay=15)
        self.assertEqual(len(prepare(sample, ids)), 5)
        sample["posts"][0].pop("delay")
        with self.assertRaises(ValueError):
            prepare(sample, ids)
