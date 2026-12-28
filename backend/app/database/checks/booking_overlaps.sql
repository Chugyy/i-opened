-- Lecture seule. RDV confirmes d'un meme proprietaire qui se chevauchent (0 ligne attendue).
-- A lancer avant et apres la mise en ligne : psql ... -f booking_overlaps.sql
SELECT a.id AS booking_a, b.id AS booking_b, a.starts_at AS start_a, b.starts_at AS start_b,
       ca.name AS calendar_a, cb.name AS calendar_b
FROM bookings a
JOIN calendars ca ON ca.id = a.calendar_id
JOIN calendars cb ON cb.user_id = ca.user_id
JOIN bookings b ON b.calendar_id = cb.id AND a.id < b.id
WHERE a.status = 'confirmed' AND b.status = 'confirmed'
  AND a.starts_at < b.ends_at AND a.ends_at > b.starts_at
ORDER BY a.starts_at
