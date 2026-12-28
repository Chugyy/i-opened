-- Migration 004 : un creneau pris ne peut pas etre repris.
-- Deux RDV 'confirmed' d'un meme proprietaire ne se chevauchent jamais (tous agendas confondus).
-- Rejouable. Un trigger (et non une contrainte EXCLUDE) pour s'installer meme si des doublons
-- existent deja : ils restent en l'etat, seuls les nouveaux sont refuses.

ALTER TABLE bookings ADD COLUMN IF NOT EXISTS prospect_timezone VARCHAR(64);

CREATE OR REPLACE FUNCTION bookings_no_overlap() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    owner UUID;
BEGIN
    IF NEW.status <> 'confirmed' THEN
        RETURN NEW;
    END IF;
    -- Rien ne bouge sur le creneau (ex. ajout de gcal_event_id) : pas de controle.
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'confirmed' AND OLD.calendar_id = NEW.calendar_id
           AND OLD.starts_at = NEW.starts_at AND OLD.ends_at = NEW.ends_at THEN
            RETURN NEW;
        END IF;
    END IF;

    SELECT user_id INTO owner FROM calendars WHERE id = NEW.calendar_id;
    -- Les ecritures d'un meme proprietaire passent une par une, jusqu'au COMMIT.
    PERFORM pg_advisory_xact_lock(hashtextextended(owner::text, 0));

    IF EXISTS (
        SELECT 1 FROM bookings b JOIN calendars c ON c.id = b.calendar_id
        WHERE c.user_id = owner AND b.status = 'confirmed' AND b.id <> NEW.id
          AND b.starts_at < NEW.ends_at AND b.ends_at > NEW.starts_at
    ) THEN
        RAISE EXCEPTION 'booking overlaps a confirmed booking'
            USING ERRCODE = 'exclusion_violation', CONSTRAINT = 'bookings_no_overlap';
    END IF;
    RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS bookings_no_overlap ON bookings;
CREATE TRIGGER bookings_no_overlap
    BEFORE INSERT OR UPDATE OF calendar_id, starts_at, ends_at, status ON bookings
    FOR EACH ROW EXECUTE FUNCTION bookings_no_overlap();

-- Verification prealable : signale les doublons deja presents, sans bloquer.
DO $$
DECLARE
    pairs INTEGER;
BEGIN
    SELECT count(*) INTO pairs
    FROM bookings a
    JOIN calendars ca ON ca.id = a.calendar_id
    JOIN calendars cb ON cb.user_id = ca.user_id
    JOIN bookings b ON b.calendar_id = cb.id AND a.id < b.id
    WHERE a.status = 'confirmed' AND b.status = 'confirmed'
      AND a.starts_at < b.ends_at AND a.ends_at > b.starts_at;
    IF pairs > 0 THEN
        RAISE WARNING '% paire(s) de RDV confirmes se chevauchent deja : voir app/database/checks/booking_overlaps.sql', pairs;
    END IF;
END
$$;
