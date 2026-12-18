-- Datadog RUM error landing table for Power BI.
-- Append-only; filter by timestamp_utc (or inserted_at) in Power BI.

CREATE TABLE dbo.rum_errors (
    id                    BIGINT IDENTITY(1,1) PRIMARY KEY,
    rum_event_id          NVARCHAR(64),
    timestamp_utc         DATETIME2,
    error_type            NVARCHAR(255),
    error_message         NVARCHAR(4000),
    error_handling        NVARCHAR(64),
    error_source          NVARCHAR(64),
    error_sdk_id          NVARCHAR(128),
    error_fingerprint     NVARCHAR(255),
    stack_top_frame       NVARCHAR(500),
    issue_id              NVARCHAR(128),
    session_id            NVARCHAR(64),
    service               NVARCHAR(255),
    application_id        NVARCHAR(64),
    application_name      NVARCHAR(255),
    view_url              NVARCHAR(2000),
    view_url_path_group   NVARCHAR(500),
    view_id               NVARCHAR(64),
    env                   NVARCHAR(64),
    version               NVARCHAR(64),
    usr_name              NVARCHAR(255),
    usr_id                NVARCHAR(128),
    geo_country           NVARCHAR(64),
    geo_city              NVARCHAR(128),
    device_type           NVARCHAR(64),
    os_name               NVARCHAR(64),
    os_version_major      NVARCHAR(16),
    browser_name          NVARCHAR(64),
    browser_version_major NVARCHAR(16),
    fetch_window_from     DATETIME2,
    fetch_window_to       DATETIME2,
    inserted_at           DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE INDEX IX_rum_errors_timestamp_utc ON dbo.rum_errors(timestamp_utc);
CREATE INDEX IX_rum_errors_inserted_at   ON dbo.rum_errors(inserted_at);
