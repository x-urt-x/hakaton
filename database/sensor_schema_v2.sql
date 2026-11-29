-- PostgreSQL 17. Run in an empty acoustic database as postgres.
-- The importer decodes the wire format and supplies all physical units and UTC times.
BEGIN;

CREATE TABLE observations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL CHECK (length(btrim(source)) > 0),
    session_id bigint NOT NULL,
    device_id text NOT NULL CHECK (length(device_id) > 0),
    sensor_type smallint NOT NULL CHECK (sensor_type BETWEEN 0 AND 7),
    protocol_version smallint NOT NULL DEFAULT 1 CHECK (protocol_version > 0),
    message_uid text,
    message_date_utc timestamptz NOT NULL,
    observation_start_utc timestamptz,
    observation_end_utc timestamptz,
    interval_ms integer NOT NULL CHECK (interval_ms > 0),
    payload bytea NOT NULL CHECK (octet_length(payload) = 20),
    position_date_utc timestamptz,
    latitude double precision CHECK (latitude BETWEEN -90 AND 90),
    longitude double precision CHECK (longitude BETWEEN -180 AND 180),
    altitude_m real,
    position_error_radius_m real CHECK (position_error_radius_m >= 0),
    CHECK (num_nonnulls(latitude, longitude) IN (0, 2)),
    CHECK (num_nonnulls(observation_start_utc, observation_end_utc) IN (0, 2)),
    CHECK (observation_end_utc > observation_start_utc),
    UNIQUE (id, sensor_type)
);

CREATE TABLE acoustic (
    id bigint PRIMARY KEY,
    sensor_type smallint NOT NULL DEFAULT 0 CHECK (sensor_type = 0),
    pulse_type text NOT NULL CHECK (pulse_type IN ('none', 'single', 'dual', 'periodic')),
    clipping boolean NOT NULL,
    -- Quantized estimates in ADC RMS units, not sound pressure level.
    slow_start_level real NOT NULL CHECK (slow_start_level BETWEEN 0 AND 510),
    slow_end_level real NOT NULL CHECK (slow_end_level BETWEEN 0 AND 510),
    slow_peak_level real NOT NULL CHECK (slow_peak_level BETWEEN 0 AND 510),
    slow_peak_utc timestamptz,
    slow_left_utc timestamptz,
    slow_right_utc timestamptz,
    slow_low_share real CHECK (slow_low_share BETWEEN 0 AND 1),
    slow_mid_share real CHECK (slow_mid_share BETWEEN 0 AND 1),
    slow_high_share real CHECK (slow_high_share BETWEEN 0 AND 1),
    CHECK (num_nonnulls(slow_low_share, slow_mid_share, slow_high_share) IN (0, 3)),
    CHECK (slow_left_utc <= slow_peak_utc),
    CHECK (slow_right_utc >= slow_peak_utc),
    UNIQUE (id, pulse_type),
    FOREIGN KEY (id, sensor_type) REFERENCES observations (id, sensor_type) ON DELETE CASCADE
);

-- Placeholders until the corresponding sensor protocols are finalized.
-- Undecoded template bits remain exclusively in observations.payload.
CREATE TABLE radiation (
    id bigint PRIMARY KEY,
    sensor_type smallint NOT NULL DEFAULT 1 CHECK (sensor_type = 1),
    template_id smallint NOT NULL CHECK (template_id BETWEEN 0 AND 15),
    FOREIGN KEY (id, sensor_type) REFERENCES observations (id, sensor_type) ON DELETE CASCADE
);

CREATE TABLE gnss (
    id bigint PRIMARY KEY,
    sensor_type smallint NOT NULL DEFAULT 2 CHECK (sensor_type = 2),
    template_id smallint NOT NULL CHECK (template_id BETWEEN 0 AND 15),
    FOREIGN KEY (id, sensor_type) REFERENCES observations (id, sensor_type) ON DELETE CASCADE
);

CREATE TABLE pulse_single (
    id bigint PRIMARY KEY,
    pulse_type text NOT NULL DEFAULT 'single' CHECK (pulse_type = 'single'),
    peak_utc timestamptz,
    start_utc timestamptz,
    end_utc timestamptz,
    peak_level real NOT NULL CHECK (peak_level BETWEEN 0 AND 510),
    -- Independently encoded duration; may differ from end_utc - start_utc.
    duration_ms integer CHECK (duration_ms > 0),
    dominant_frequency_hz real CHECK (dominant_frequency_hz > 0),
    low_share real CHECK (low_share BETWEEN 0 AND 1),
    mid_share real CHECK (mid_share BETWEEN 0 AND 1),
    high_share real CHECK (high_share BETWEEN 0 AND 1),
    CHECK (num_nonnulls(low_share, mid_share, high_share) IN (0, 3)),
    CHECK (start_utc <= peak_utc),
    CHECK (end_utc >= peak_utc),
    FOREIGN KEY (id, pulse_type) REFERENCES acoustic (id, pulse_type) ON DELETE CASCADE
);

CREATE TABLE pulse_dual (
    id bigint PRIMARY KEY,
    pulse_type text NOT NULL DEFAULT 'dual' CHECK (pulse_type = 'dual'),
    peak_1_utc timestamptz,
    peak_level_1 real NOT NULL CHECK (peak_level_1 BETWEEN 0 AND 510),
    dominant_frequency_1_hz real CHECK (dominant_frequency_1_hz > 0),
    duration_1_min_ms integer NOT NULL CHECK (duration_1_min_ms >= 0),
    duration_1_max_ms integer CHECK (duration_1_max_ms > duration_1_min_ms),
    peak_2_utc timestamptz,
    peak_level_2 real NOT NULL CHECK (peak_level_2 BETWEEN 0 AND 510),
    dominant_frequency_2_hz real CHECK (dominant_frequency_2_hz > 0),
    duration_2_min_ms integer NOT NULL CHECK (duration_2_min_ms >= 0),
    duration_2_max_ms integer CHECK (duration_2_max_ms > duration_2_min_ms),
    extra_count smallint NOT NULL CHECK (extra_count BETWEEN 0 AND 3),
    CHECK (peak_2_utc >= peak_1_utc),
    FOREIGN KEY (id, pulse_type) REFERENCES acoustic (id, pulse_type) ON DELETE CASCADE
);

CREATE TABLE pulse_periodic (
    id bigint PRIMARY KEY,
    pulse_type text NOT NULL DEFAULT 'periodic' CHECK (pulse_type = 'periodic'),
    first_peak_utc timestamptz,
    mean_period_ms integer CHECK (mean_period_ms > 0),
    impulse_count smallint NOT NULL CHECK (impulse_count BETWEEN 1 AND 255),
    mean_peak_level real NOT NULL CHECK (mean_peak_level BETWEEN 0 AND 510),
    period_jitter real NOT NULL CHECK (period_jitter BETWEEN 0 AND 1),
    mean_duration_ms integer CHECK (mean_duration_ms > 0),
    dominant_frequency_hz real CHECK (dominant_frequency_hz > 0),
    FOREIGN KEY (id, pulse_type) REFERENCES acoustic (id, pulse_type) ON DELETE CASCADE
);

CREATE INDEX observations_scope_time_idx ON observations (source, session_id, observation_start_utc);
CREATE INDEX observations_device_time_idx ON observations (source, session_id, device_id, observation_start_utc);
CREATE UNIQUE INDEX observations_message_uid_idx
    ON observations (source, session_id, device_id, message_uid)
    WHERE message_uid IS NOT NULL;

COMMENT ON COLUMN observations.source IS 'Input transport assigned by the importer: simulation, serial, kineis, etc.';
COMMENT ON COLUMN observations.session_id IS 'User-assigned session identifier scoped by source';
COMMENT ON COLUMN observations.protocol_version IS 'Decoder format version assigned by the importer, not a wire field';
COMMENT ON COLUMN observations.payload IS '20 protocol bytes without transport padding';
COMMENT ON COLUMN observations.interval_ms IS 'Known acquisition interval even if absolute UTC cannot be resolved';
COMMENT ON COLUMN observations.observation_start_utc IS 'NULL if the importer cannot resolve absolute UTC unambiguously';
COMMENT ON COLUMN observations.latitude IS 'WGS84 degrees; simulator coordinates converted before import';
COMMENT ON COLUMN observations.longitude IS 'WGS84 degrees; simulator coordinates converted before import';
COMMENT ON COLUMN acoustic.slow_left_utc IS 'Observed left -3 dB crossing; NULL if undefined';
COMMENT ON COLUMN acoustic.slow_right_utc IS 'Observed right -3 dB crossing; NULL if undefined';
COMMENT ON COLUMN pulse_single.start_utc IS 'Estimated detector threshold boundary, not a physical event start';
COMMENT ON COLUMN pulse_single.end_utc IS 'Estimated detector threshold boundary, not a physical event end';
COMMENT ON COLUMN pulse_single.duration_ms IS 'Independently encoded duration in ms; NULL if undefined';
COMMENT ON COLUMN pulse_dual.duration_1_min_ms IS 'Exclusive lower bound in ms';
COMMENT ON COLUMN pulse_dual.duration_1_max_ms IS 'Inclusive upper bound in ms; NULL means unbounded';
COMMENT ON COLUMN pulse_dual.duration_2_min_ms IS 'Exclusive lower bound in ms';
COMMENT ON COLUMN pulse_dual.duration_2_max_ms IS 'Inclusive upper bound in ms; NULL means unbounded';
COMMENT ON COLUMN pulse_dual.extra_count IS '3 means three or more additional fragments';
COMMENT ON COLUMN pulse_periodic.impulse_count IS '255 means 255 or more fragments';
COMMENT ON COLUMN pulse_periodic.period_jitter IS 'Mean absolute difference of successive periods divided by mean period; saturated at 1';

COMMIT;
