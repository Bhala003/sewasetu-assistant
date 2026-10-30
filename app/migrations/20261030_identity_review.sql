-- Additive migration for exact normalized name + DOB cross-mobile review flags.
-- Review evidence stores only the outcome and related application IDs; it never
-- stores an extracted identification number, photo, or OCR text.
CREATE TABLE IF NOT EXISTS application_identity_reviews (
    application_id INTEGER PRIMARY KEY REFERENCES applications(id),
    outcome VARCHAR(20) CHECK (outcome IN ('SAME_PERSON', 'DIFFERENT_PERSON')),
    reviewed_by VARCHAR(50),
    reviewed_at TIMESTAMP,
    CHECK ((outcome IS NULL AND reviewed_by IS NULL AND reviewed_at IS NULL)
        OR (outcome IS NOT NULL AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS application_identity_review_matches (
    application_id INTEGER NOT NULL REFERENCES application_identity_reviews(application_id),
    matched_application_id INTEGER NOT NULL REFERENCES applications(id),
    PRIMARY KEY (application_id, matched_application_id),
    CHECK (application_id <> matched_application_id)
);

CREATE INDEX IF NOT EXISTS idx_app_identity_name_dob
    ON applications (lower(regexp_replace(btrim(applicant_name), '[[:space:]]+', ' ', 'g')), dob);

-- Two-way applicant/admin remarks for correction and document re-upload.
CREATE TABLE IF NOT EXISTS application_remarks (
    id SERIAL PRIMARY KEY,
    application_id INTEGER NOT NULL REFERENCES applications(id),
    author_role VARCHAR(12) NOT NULL CHECK (author_role IN ('ADMIN', 'APPLICANT')),
    author VARCHAR(80) NOT NULL,
    message VARCHAR(1000) NOT NULL,
    created_at TIMESTAMP NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_application_remarks_app_time
    ON application_remarks (application_id, created_at, id);
