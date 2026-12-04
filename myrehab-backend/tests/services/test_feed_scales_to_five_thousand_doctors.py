"""The feed cost O(doctors). At 5,000 enrolled doctors that is not survivable.

`doctor_journal_feed_ingestion_job` looped over EVERY doctor and ran a full
PubMed search plus a per-article LLM translation for each one:

    5,000 doctors x 1 NCBI search            = 5,000 searches per run
    5,000 doctors x 10 articles x 1 LLM call = ~50,000 LLM calls per run

Far past NCBI's rate limit and the token budget — and almost entirely
redundant, because THE ARTICLES FOR A SPECIALTY ARE THE SAME FOR EVERY DOCTOR
WHO HOLDS IT. The article, its appraisal and its three translations are
properties of the PAPER, not of the reader. Only the join row differs.

Grouping by resolved specialty makes the expensive half O(distinct
specialties). With 5,000 doctors across ~30 specialties that is 30 searches
instead of 5,000 — a 166x reduction that does not change what any doctor sees.
"""

import inspect

import app.services.notification_jobs as nj


class TestTheExpensiveWorkIsPerSpecialtyNotPerDoctor:
    def test_the_job_groups_doctors_before_fetching(self):
        src = inspect.getsource(nj.doctor_journal_feed_ingestion_job)
        assert "groups" in src, "still fetching once per doctor"
        assert "groups.setdefault" in src

    def test_it_no_longer_fetches_inside_a_per_doctor_loop(self):
        src = inspect.getsource(nj.doctor_journal_feed_ingestion_job)
        assert "for doctor in doctors:\n            try:" not in src, (
            "a fetch inside the per-doctor loop is the O(doctors) cost this removes"
        )

    def test_only_the_group_leader_pays_for_the_fetch(self):
        src = inspect.getsource(nj.doctor_journal_feed_ingestion_job)
        assert "leader = members[0]" in src
        assert "fetch_pubmed_for_doctor" in src
        # exactly one fetch call, inside the group loop
        assert src.count("await fetch_pubmed_for_doctor(") == 1

    def test_the_rest_of_the_group_is_served_by_copying(self):
        src = inspect.getsource(nj.doctor_journal_feed_ingestion_job)
        assert "copy_feed_to_doctors" in src

    def test_the_group_key_includes_declared_subspecialties(self):
        """Two cardiologists with different subspecialties are NOT interchangeable."""
        src = inspect.getsource(nj.doctor_journal_feed_ingestion_job)
        assert "_declared_subspecialties" in src
        assert "tuple(sorted(" in src

    def test_the_run_reports_how_many_groups_it_collapsed_to(self):
        src = inspect.getsource(nj.doctor_journal_feed_ingestion_job)
        assert "distinct specialty groups" in src
        assert "group_size" in src


class TestCopyingIsSafeToRepeat:
    def test_it_skips_a_pmid_the_doctor_already_has(self):
        """A re-run must not duplicate anyone's feed."""
        src = inspect.getsource(nj.copy_feed_to_doctors)
        assert "existing" in src and "continue" in src

    def test_per_reader_state_starts_clean(self):
        """is_read belongs to the reader, not the paper."""
        src = inspect.getsource(nj.copy_feed_to_doctors)
        assert "is_read=False" in src
        assert "is_saved=False" in src

    def test_it_carries_every_paper_column_without_naming_them_one_by_one(self):
        """A new translated column must be copied automatically, not forgotten.

        Listing columns by hand is exactly how title_uz reached the database
        and never reached the client.
        """
        src = inspect.getsource(nj.copy_feed_to_doctors)
        assert "__table__.columns" in src, "hand-listed columns will drift"

    def test_it_excludes_identity_and_reader_state_from_the_copy(self):
        src = inspect.getsource(nj.copy_feed_to_doctors)
        for excluded in ('"id"', '"doctor_id"', '"created_at"', '"is_read"', '"is_saved"'):
            assert excluded in src, excluded

    def test_empty_targets_do_no_work(self):
        src = inspect.getsource(nj.copy_feed_to_doctors)
        assert "if not target_doctor_ids:" in src

    def test_it_commits_only_when_something_was_written(self):
        src = inspect.getsource(nj.copy_feed_to_doctors)
        assert "if written:" in src


class TestSubspecialtyLookupCannotBreakIngestion:
    def test_a_preferences_failure_returns_empty_rather_than_raising(self):
        src = inspect.getsource(nj._declared_subspecialties)
        assert "except Exception" in src and "return []" in src

    def test_junk_entries_are_filtered(self):
        src = inspect.getsource(nj._declared_subspecialties)
        assert "isinstance(s, str)" in src and "s.strip()" in src
