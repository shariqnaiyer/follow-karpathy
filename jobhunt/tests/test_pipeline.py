"""Offline tests: exercise real parsing/filter/output code against canned
ATS payloads via a fake session (no network needed)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobhunt import ats, output
from jobhunt.filters import LocationFilter, RoleFilter, apply_filters, dedup
from jobhunt.models import Job, parse_epoch, strip_html
from jobhunt.store import JobStore


class FakeResp:
    def __init__(self, payload):
        self._p = payload
        self.status_code = 200

    def json(self):
        return self._p

    def raise_for_status(self):
        pass


class FakeSession:
    """Returns queued payloads regardless of URL/verb."""
    def __init__(self, payload):
        self.payload = payload

    def get(self, url, **kw):
        return FakeResp(self.payload)

    def post(self, url, **kw):
        return FakeResp(self.payload)


GREENHOUSE = {"jobs": [
    {"id": 1, "title": "Senior GPU Kernel Engineer",
     "location": {"name": "Toronto, Canada"},
     "absolute_url": "https://boards.greenhouse.io/x/jobs/1",
     "updated_at": "2026-07-01T12:00:00-04:00",
     "departments": [{"name": "Systems"}],
     "content": "Write &lt;b&gt;CUDA&lt;/b&gt; kernels and optimize inference."},
    {"id": 2, "title": "Account Executive",
     "location": {"name": "Remote - US"},
     "absolute_url": "https://boards.greenhouse.io/x/jobs/2",
     "updated_at": "2026-06-20T12:00:00-04:00",
     "departments": [{"name": "Sales"}],
     "content": "Sell our GPU cloud."},
]}

LEVER = [
    {"id": "abc", "text": "ML Performance Engineer",
     "categories": {"location": "Remote (Canada)", "team": "Inference"},
     "hostedUrl": "https://jobs.lever.co/x/abc",
     "createdAt": 1751328000000,
     "descriptionPlain": "Optimize Triton kernels and vLLM serving."},
]

ASHBY = {"jobs": [
    {"id": "u1", "title": "Inference Engineer",
     "location": "San Francisco", "isRemote": False,
     "department": "Engineering",
     "jobUrl": "https://jobs.ashbyhq.com/x/u1",
     "publishedDate": "2026-06-28",
     "descriptionPlain": "Own the inference stack, paged attention, FP8."},
]}


class TestParsers(unittest.TestCase):
    def test_greenhouse(self):
        jobs = ats.fetch_greenhouse(FakeSession(GREENHOUSE), {"name": "X", "token": "x"})
        self.assertEqual(len(jobs), 2)
        j = jobs[0]
        self.assertEqual(j.title, "Senior GPU Kernel Engineer")
        self.assertEqual(j.location, "Toronto, Canada")
        self.assertIn("CUDA", j.description)
        self.assertNotIn("<b>", j.description)  # html stripped
        self.assertEqual(j.posted_at, "2026-07-01")

    def test_lever_epoch(self):
        jobs = ats.fetch_lever(FakeSession(LEVER), {"name": "X", "token": "x"})
        self.assertEqual(jobs[0].posted_at, "2025-07-01")  # 1751328000000ms
        self.assertTrue(jobs[0].remote)

    def test_ashby(self):
        jobs = ats.fetch_ashby(FakeSession(ASHBY), {"name": "X", "token": "x"})
        self.assertEqual(jobs[0].title, "Inference Engineer")
        self.assertEqual(jobs[0].posted_at, "2026-06-28")


WORKABLE = {"results": [
    {"title": "Kernel Engineer", "shortcode": "ABC123",
     "department": "ML Efficiency", "city": "Paris", "country": "France",
     "workplace": "remote", "url": "https://apply.workable.com/x/j/ABC123/",
     "published_on": "2026-06-15"},
], "nextPage": None}


class TestWorkable(unittest.TestCase):
    def test_workable_parse(self):
        jobs = ats.fetch_workable(FakeSession(WORKABLE), {"name": "X", "token": "x"})
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertEqual(j.title, "Kernel Engineer")
        self.assertTrue(j.remote)
        self.assertEqual(j.posted_at, "2026-06-15")
        self.assertIn("Paris", j.location)


class TestFilters(unittest.TestCase):
    def setUp(self):
        self.role = RoleFilter(
            include=["cuda", "triton", "inference", "kernel"],
            title_boost=["kernel", "inference"],
            exclude=["account executive", "sales"])
        self.jobs = (
            ats.fetch_greenhouse(FakeSession(GREENHOUSE), {"name": "X", "token": "x"})
            + ats.fetch_lever(FakeSession(LEVER), {"name": "Y", "token": "y"})
            + ats.fetch_ashby(FakeSession(ASHBY), {"name": "Z", "token": "z"}))

    def test_role_keeps_relevant_drops_sales(self):
        loc = LocationFilter(allow=[], remote_ok=True)
        # allow everything location-wise for this test
        loc = LocationFilter(allow=["toronto", "san francisco", "canada"], remote_ok=True)
        kept = apply_filters(self.jobs, self.role, loc)
        titles = {j.title for j in kept}
        self.assertIn("Senior GPU Kernel Engineer", titles)
        self.assertIn("ML Performance Engineer", titles)
        self.assertIn("Inference Engineer", titles)
        self.assertNotIn("Account Executive", titles)  # excluded

    def test_location_canada_only(self):
        loc = LocationFilter(allow=["canada"], remote_ok=False)
        kept = apply_filters(self.jobs, self.role, loc)
        # Both Canadian roles qualify (Toronto,Canada + Remote(Canada));
        # the San Francisco role is dropped since remote auto-keep is off.
        self.assertEqual({j.title for j in kept},
                         {"Senior GPU Kernel Engineer", "ML Performance Engineer"})

    def test_remote_kept(self):
        loc = LocationFilter(allow=["nowhere"], remote_ok=True)
        kept = apply_filters(self.jobs, self.role, loc)
        self.assertIn("ML Performance Engineer", {j.title for j in kept})

    def test_matched_keywords_recorded(self):
        loc = LocationFilter(allow=["toronto"], remote_ok=True)
        kept = apply_filters(self.jobs, self.role, loc)
        kernel = next(j for j in kept if "Kernel" in j.title)
        self.assertTrue(kernel.matched_keywords)


class TestDedup(unittest.TestCase):
    def test_dedup_same_url(self):
        a = Job(company="X", title="Kernel Eng", url="http://a", source="greenhouse")
        b = Job(company="X", title="Kernel Eng", url="http://a", source="ashby")
        c = Job(company="X", title="Other", url="http://b", source="lever")
        out = dedup([a, b, c])
        self.assertEqual(len(out), 2)

    def test_dedup_same_company_title(self):
        a = Job(company="X", title="Kernel Eng", url="http://a", source="greenhouse",
                location="Toronto")
        b = Job(company="X", title="Kernel Eng", url="http://different", source="hn-hiring",
                location="Toronto")
        out = dedup([a, b])
        self.assertEqual(len(out), 1)


class TestOutput(unittest.TestCase):
    def setUp(self):
        self.jobs = [
            Job(company="Cohere", title="ML Perf Engineer", url="http://a",
                source="ashby", location="Toronto", posted_at="2026-07-01",
                matched_keywords=["inference"]),
            Job(company="NVIDIA", title="CUDA Kernel Engineer", url="http://b",
                source="workday", location="Remote", remote=True,
                matched_keywords=["cuda", "kernel"]),
        ]

    def test_json(self):
        s = output.to_json(self.jobs)
        self.assertIn("Cohere", s)
        self.assertIn("uid", s)

    def test_csv(self):
        s = output.to_csv(self.jobs)
        self.assertIn("company,title", s)
        self.assertIn("CUDA Kernel Engineer", s)

    def test_markdown(self):
        s = output.to_markdown(self.jobs)
        self.assertIn("## ", s)
        self.assertIn("[CUDA Kernel Engineer](http://b)", s)

    def test_console(self):
        s = output.to_console(self.jobs)
        self.assertIn("COMPANY", s)
        self.assertIn("2 roles total", s)


class TestStore(unittest.TestCase):
    def test_new_since_last_run(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.db")
            j1 = Job(company="X", title="A", url="http://1", source="s")
            j2 = Job(company="X", title="B", url="http://2", source="s")
            store = JobStore(path)
            new = store.sync([j1, j2])
            self.assertEqual(len(new), 2)          # all new first time
            j3 = Job(company="X", title="C", url="http://3", source="s")
            new2 = store.sync([j1, j2, j3])
            self.assertEqual([j.title for j in new2], ["C"])  # only the new one
            store.close()


class TestHelpers(unittest.TestCase):
    def test_strip_html(self):
        self.assertEqual(strip_html("<p>a &amp; b</p>"), "a & b")

    def test_parse_epoch_ms(self):
        self.assertEqual(parse_epoch(1751328000000), "2025-07-01")

    def test_job_coerces_messy_fields(self):
        # a source handing us a list/None/number must not break haystack()
        j = Job(company="X", title="Kernel Eng", url="u", source="s",
                department=["ML", "Systems"], location=None, description=123)
        self.assertEqual(j.department, "ML, Systems")
        self.assertEqual(j.location, "")
        self.assertEqual(j.description, "123")
        self.assertIn("kernel eng", j.haystack())  # no crash


if __name__ == "__main__":
    unittest.main(verbosity=2)
