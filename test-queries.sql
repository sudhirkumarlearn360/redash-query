-- Test queries for Simple Dash, database: counselqueue
-- Put the cursor inside one query and press Cmd/Ctrl+Enter: only that statement runs.
-- "Expected" is what the health check should say. Click 🩺 Check health to see it without running.
-- Approval: only HEAVY queries (Slow / Will choke, APPROVAL_LEVEL in .env) need an approver's OK to run.
-- Queries 1-9 run straight away for any Analyst; 10 and 11 need approval (approvers: "Run anyway").


-- 1) FAST: primary-key range. Uses the PRIMARY index, reads about 100 rows.
SELECT id, dummy_token, created_at, dummy_status
FROM dummy_100k
WHERE id BETWEEN 1000 AND 1100;


-- 2) FUNCTION ON A COLUMN: DATE(created_at) in WHERE blocks any index, so it scans all ~195k rows.
--    Expected: "function on a column" finding + full table scan with a CREATE INDEX tip. Chart: line, X=day, Y=total.
SELECT DATE(created_at)                      AS day,
       COUNT(*)                              AS total,
       SUM(dummy_status = 1)                 AS active,
       ROUND(100 * AVG(dummy_status = 1), 1) AS active_pct
FROM dummy_100k
WHERE DATE(created_at) >= '2026-11-15'
GROUP BY DATE(created_at)
ORDER BY day;


-- 3) SAME RESULT, SARGABLE: a range on the raw column. With an index on created_at this becomes a range read.
SELECT DATE(created_at)                      AS day,
       COUNT(*)                              AS total,
       SUM(dummy_status = 1)                 AS active,
       ROUND(100 * AVG(dummy_status = 1), 1) AS active_pct
FROM dummy_100k
WHERE created_at >= '2026-11-15'
GROUP BY DATE(created_at)
ORDER BY day;


-- 4) LEADING WILDCARD: LIKE '%...' can't use uk_dummy_token. Expected: "LIKE starts with %" finding.
SELECT dummy_status, COUNT(*) AS n
FROM dummy_100k
WHERE dummy_token LIKE '%-99%'
GROUP BY dummy_status;


-- 5) CTE + WINDOW FUNCTIONS: running total and daily rank per status (temporary table + sort).
WITH daily AS (
  SELECT DATE(created_at) AS day, dummy_status, COUNT(*) AS n
  FROM dummy_100k
  GROUP BY DATE(created_at), dummy_status
)
SELECT day, dummy_status, n,
       SUM(n) OVER (PARTITION BY dummy_status ORDER BY day)   AS running_total,
       RANK()  OVER (PARTITION BY day ORDER BY n DESC)        AS rank_in_day,
       ROUND(100 * n / SUM(n) OVER (PARTITION BY day), 1)     AS pct_of_day
FROM daily
ORDER BY day, dummy_status;


-- 6) MULTI-JOIN REPORT: counsellor performance per city (small tables, joins use indexes).
--    Chart: bar, X=counsellor, Y=students.
SELECT c.city,
       co.name                                                          AS counsellor,
       COUNT(DISTINCT s.id)                                             AS students,
       COUNT(DISTINCT CASE WHEN s.status = 'done' THEN s.id END)        AS done,
       COUNT(DISTINCT CASE WHEN s.status = 'waiting' THEN s.id END)     AS waiting,
       ROUND(AVG(TIMESTAMPDIFF(MINUTE, s.queue_at, s.called_at)), 1)    AS avg_wait_min,
       ROUND(AVG(s.rating), 2)                                          AS avg_rating,
       COUNT(n.id)                                                      AS notes
FROM queue_student s
JOIN centres_centre c          ON c.id = s.centre_id
JOIN counsellors_counsellor co ON co.id = s.counsellor_id
LEFT JOIN queue_note n         ON n.student_id = s.id
GROUP BY c.city, co.name
ORDER BY students DESC;


-- 7) JSON_TABLE: unpack the exams JSON array, students per exam and stream. Chart: pie, X=exam, Y=students.
SELECT j.exam, s.stream, COUNT(*) AS students
FROM queue_student s,
     JSON_TABLE(s.exams, '$[*]' COLUMNS (exam VARCHAR(40) PATH '$')) AS j
GROUP BY j.exam, s.stream
ORDER BY students DESC;


-- 8) FUNNEL FROM THE AUDIT LOG: conditional aggregation per centre.
SELECT c.city,
       SUM(e.verb = 'checked_in') AS checked_in,
       SUM(e.verb = 'called')     AS called,
       SUM(e.verb = 'started')    AS started,
       SUM(e.verb = 'completed')  AS completed,
       ROUND(100 * SUM(e.verb = 'completed') / NULLIF(SUM(e.verb = 'checked_in'), 0), 1) AS completion_pct
FROM queue_auditevent e
JOIN centres_centre c ON c.id = e.centre_id
GROUP BY c.city;


-- 9) CORRELATED SUBQUERY + OR: per-student latest audit event (index on (student_id, at) helps the subquery).
SELECT s.id, s.name, s.status, e.verb AS last_event, e.at AS last_event_at
FROM queue_student s
LEFT JOIN queue_auditevent e
       ON e.student_id = s.id
      AND e.at = (SELECT MAX(e2.at) FROM queue_auditevent e2 WHERE e2.student_id = s.id)
WHERE s.status = 'waiting' OR s.priority > 0
ORDER BY s.queue_at;


-- 10) WILL CHOKE: non-equi self-join on an unindexed column (~195k x 195k = 3.8 billion row pairs).
--     Expected: "Will choke" -> Analyst: "needs approval" (save + Request approval).
--     Approver: Run anyway / Cancel. Press CANCEL: running it would hit the 30 s timeout.
SELECT a.id, COUNT(b.id) AS created_same_minute
FROM dummy_100k a
JOIN dummy_100k b
  ON b.created_at BETWEEN a.created_at AND a.created_at + INTERVAL 1 MINUTE
 AND b.id <> a.id
GROUP BY a.id
ORDER BY created_same_minute DESC
LIMIT 20;


-- 11) WILL CHOKE: accidental cross join (forgot the ON). Expected: "Will choke" + "Join without an equality
--     condition", ~3.8 billion row pairs -> needs approval before it can run.
SELECT COUNT(*)
FROM dummy_100k a, dummy_100k b
WHERE a.dummy_status = 1;


-- 12) BLOCKED BY THE SAFETY CHECK (each should show an error, nothing runs):
-- DELETE FROM dummy_100k WHERE id = 1;
-- SELECT * FROM dummy_100k FOR UPDATE;
-- SELECT SLEEP(10);
