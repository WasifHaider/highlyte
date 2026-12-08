-- Replace moment (phase 4): earlier versions of a clip, oldest first, each a
-- copy of the clip row as it was (spec, style, media, caption and trim
-- edits), so Undo can put it back. At most HIGHLYTE_MAX_REVISIONS (3) are
-- kept; their media stays until they drop off.
alter table clips add column if not exists revisions jsonb;
