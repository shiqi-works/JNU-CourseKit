"""Real server timer and browser bridge, using only the loopback school fixture."""
import asyncio
import time
import unittest

from tests import test_managed_enrollment as fixture


class StageCadence(fixture.ManagedEnrollment):
    def school(self, op, data):
        reply = super().school(op, data)
        if op in ("capacity", "capacity.do") and self.ops.count(op) <= getattr(self, "full_polls", 0):
            reply["data"]["numberOfSelected"] = 40
        return reply

    async def test_full_then_release_at_one_second_intervals(self):
        self.full_polls = 4
        starts, finishes, result_reads = [], [], []
        submitted = []
        request = self.mgr.edge.request

        async def delayed(ws, account, op, payload, timeout):
            if op != "capacity":
                if op == "volunteer.do":
                    submitted.append(time.monotonic())
                elif len(finishes)==5 and not submitted:
                    await asyncio.sleep(.10)
                return await request(ws, account, op, payload, timeout)
            starts.append(time.monotonic())
            result_reads.append(self.ops.count("courseResult.do"))
            await asyncio.sleep(.12)
            reply = await request(ws, account, op, payload, timeout)
            finishes.append(time.monotonic())
            return reply

        self.mgr.edge.request = delayed
        # This scenario also asserts a single form for 004, confirmed selection,
        # no pending journal entry, and an automatically disabled job.
        await self.run_stage2_scenario(selected=False)
        self.assertEqual(len(starts), 5)
        self.assertEqual(len(finishes), 5)
        self.assertEqual(result_reads[:4], [result_reads[0]] * 4)
        gaps = [end - start for start, end in zip(starts, starts[1:])]
        self.assertTrue(all(.94 <= dt <= 1.25 for dt in gaps), gaps)
        self.assertLess(sum(gaps) / len(gaps), 1.11, gaps)
        self.assertTrue(all(done <= nxt for done, nxt in zip(finishes, starts[1:])))
        self.assertIn("courseResult.do", self.ops[self.ops.index("volunteer.do")+1:])
        print("Capacity gaps (s):", [round(dt, 3) for dt in gaps], "forms:", len(self.forms))
        before = self.ops[:self.ops.index("volunteer.do")]
        review = before[max(i for i,k in enumerate(before) if k in ("capacity","capacity.do")) + 1:]
        print("Release to submission (ms):", round((submitted[0]-finishes[-1])*1000), review)
        self.assertEqual(review.count("courseResult.do"),1)
        self.assertEqual(review.count("unsuccessful.do"),2)
        self.assertEqual(review[-1],"courseResult.do")
        self.assertIn("canchoose",review)


def load_tests(loader, tests, pattern):
    # The other inherited fixture cases already run in test_managed_enrollment.
    return unittest.TestSuite([StageCadence("test_full_then_release_at_one_second_intervals")])
