-- ============================================================================
-- ERP Database Migration 009: Transport (Vehicles, Routes, Stops, Assignments)
-- Target Database: erp_db (Configured via ERP_DATABASE_URL)
-- Depends on: 001_core.sql, 004_academics.sql, 005_students.sql
-- ============================================================================

-- ============================================================================
-- 1. vehicles
-- ============================================================================

CREATE TABLE IF NOT EXISTS vehicles (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id        UUID         NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    vehicle_code     VARCHAR(40)  NOT NULL,
    registration_no  VARCHAR(30)  NOT NULL,
    vehicle_type     VARCHAR(20)  NOT NULL DEFAULT 'BUS'
                         CHECK (vehicle_type IN ('BUS', 'VAN', 'MINIBUS', 'OTHER')),
    capacity         SMALLINT     NOT NULL CHECK (capacity > 0),
    driver_name      VARCHAR(100) NOT NULL,
    driver_phone     VARCHAR(20)  NOT NULL,
    helper_name      VARCHAR(100),
    helper_phone     VARCHAR(20),
    gps_device_id    VARCHAR(60),
    status           VARCHAR(20)  NOT NULL DEFAULT 'ACTIVE'
                         CHECK (status IN ('ACTIVE', 'MAINTENANCE', 'INACTIVE')),
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_vehicles_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_vehicles_school_code UNIQUE (school_id, vehicle_code),
    CONSTRAINT uq_vehicles_school_reg UNIQUE (school_id, registration_no)
);

CREATE INDEX IF NOT EXISTS idx_vehicles_school_status
    ON vehicles (school_id, status);

DROP TRIGGER IF EXISTS trg_vehicles_updated_at ON vehicles;
CREATE TRIGGER trg_vehicles_updated_at
    BEFORE UPDATE ON vehicles
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 2. transport_routes
-- ============================================================================

CREATE TABLE IF NOT EXISTS transport_routes (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id            UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    route_code           VARCHAR(40)    NOT NULL,
    route_name           VARCHAR(120)   NOT NULL,
    vehicle_id           UUID,
    default_monthly_fee  NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (default_monthly_fee >= 0),
    status               VARCHAR(20)    NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at           TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_routes_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_routes_school_code UNIQUE (school_id, route_code),
    CONSTRAINT fk_routes_vehicle
        FOREIGN KEY (school_id, vehicle_id) REFERENCES vehicles(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_transport_routes_school_status
    ON transport_routes (school_id, status);

DROP TRIGGER IF EXISTS trg_transport_routes_updated_at ON transport_routes;
CREATE TRIGGER trg_transport_routes_updated_at
    BEFORE UPDATE ON transport_routes
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 3. route_stops
-- ============================================================================

CREATE TABLE IF NOT EXISTS route_stops (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id    UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    route_id     UUID           NOT NULL,
    stop_name    VARCHAR(120)   NOT NULL,
    stop_order   SMALLINT       NOT NULL CHECK (stop_order >= 1),
    pickup_time  TIME,
    drop_time    TIME,
    monthly_fee  NUMERIC(12, 2) NOT NULL DEFAULT 0.00 CHECK (monthly_fee >= 0),
    landmark     VARCHAR(200),
    created_at   TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_route_stops_school_id UNIQUE (school_id, id),
    CONSTRAINT uq_route_stops_order UNIQUE (school_id, route_id, stop_order),
    CONSTRAINT fk_stops_route
        FOREIGN KEY (school_id, route_id) REFERENCES transport_routes(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_route_stops_route
    ON route_stops (school_id, route_id, stop_order);

DROP TRIGGER IF EXISTS trg_route_stops_updated_at ON route_stops;
CREATE TRIGGER trg_route_stops_updated_at
    BEFORE UPDATE ON route_stops
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

-- ============================================================================
-- 4. student_transport_assignments
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_transport_assignments (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    school_id           UUID           NOT NULL REFERENCES school_registry(id) ON DELETE RESTRICT,
    student_id          UUID           NOT NULL,
    academic_year_id    UUID           NOT NULL,
    route_id            UUID           NOT NULL,
    stop_id             UUID           NOT NULL,
    pickup_required     BOOLEAN        NOT NULL DEFAULT TRUE,
    drop_required       BOOLEAN        NOT NULL DEFAULT TRUE,
    custom_monthly_fee  NUMERIC(12, 2) CHECK (custom_monthly_fee IS NULL OR custom_monthly_fee >= 0),
    effective_from      DATE           NOT NULL DEFAULT CURRENT_DATE,
    effective_to        DATE,
    status              VARCHAR(20)    NOT NULL DEFAULT 'ACTIVE'
                            CHECK (status IN ('ACTIVE', 'PAUSED', 'CANCELLED')),
    created_at          TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMPTZ    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_sta_dates CHECK (effective_to IS NULL OR effective_to >= effective_from),
    CONSTRAINT uq_sta_student_year UNIQUE (school_id, student_id, academic_year_id),
    CONSTRAINT fk_sta_student
        FOREIGN KEY (school_id, student_id) REFERENCES students(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sta_year
        FOREIGN KEY (school_id, academic_year_id) REFERENCES academic_years(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sta_route
        FOREIGN KEY (school_id, route_id) REFERENCES transport_routes(school_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_sta_stop
        FOREIGN KEY (school_id, stop_id) REFERENCES route_stops(school_id, id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_sta_route_status
    ON student_transport_assignments (school_id, route_id, status);

DROP TRIGGER IF EXISTS trg_student_transport_assignments_updated_at ON student_transport_assignments;
CREATE TRIGGER trg_student_transport_assignments_updated_at
    BEFORE UPDATE ON student_transport_assignments
    FOR EACH ROW EXECUTE FUNCTION erp_set_updated_at();

