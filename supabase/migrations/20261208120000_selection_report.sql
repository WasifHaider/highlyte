-- Clip selection v3 (phases 0-1):
--   selection_report: what selection analysed, skipped windows, reject reasons
--                     (shown on the job page).
--   content_type:     what the user said the video is (auto, podcast,
--                     stream, talk, other); picks the ranker guidance.
--   selection_state:  ranker answers per transcript window, so a job that
--                     hit Groq's daily limit resumes where it stopped instead
--                     of re-spending tokens on windows it already has.
alter table jobs add column if not exists selection_report jsonb;
alter table jobs add column if not exists content_type text;
alter table jobs add column if not exists selection_state jsonb;
