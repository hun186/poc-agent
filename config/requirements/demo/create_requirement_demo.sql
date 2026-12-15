-- SRAF demo source only. Select the intended TEST database before execution.
-- No database creation, existing table modification, or production DDL.
SET NOCOUNT ON;
SET XACT_ABORT ON;

IF DB_NAME() IN (N'master', N'model', N'msdb', N'tempdb')
    THROW 51000, 'Select a dedicated test database first.', 1;

BEGIN TRY
    BEGIN TRANSACTION;
    IF OBJECT_ID(N'dbo.SRAF_Requirement_Demo') IS NOT NULL
        THROW 51001, 'Demo object already exists; no changes made.', 1;

    CREATE TABLE dbo.SRAF_Requirement_Demo (
        ITEMNO NVARCHAR(128) NOT NULL PRIMARY KEY,
        TITLE NVARCHAR(500) NOT NULL,
        CONTENT NVARCHAR(MAX) NOT NULL,
        UPDT DATETIME2(3) NOT NULL,
        DeadlineDT DATETIME2(3) NULL,
        CreateApeno INT NULL,
        UpdateApeno INT NULL,
        CrtDT DATETIME2(3) NOT NULL
    );

    -- DATETIME2 source values are local Asia/Taipei wall time (UTC+8).
    DECLARE @now DATETIME2(3) = DATEADD(HOUR, 8, SYSUTCDATETIME());
    INSERT INTO dbo.SRAF_Requirement_Demo
        (ITEMNO, TITLE, CONTENT, UPDT, DeadlineDT, CreateApeno, UpdateApeno, CrtDT)
    VALUES
        (N'DEMO-001', N'能源轉型與供應穩定', N'整理近期公開資訊中的能源政策、再生能源發展及供應穩定議題，列出主要事件、日期及來源。', @now, DATEADD(DAY, 30, @now), 9001, 9001, @now),
        (N'DEMO-002', N'國際經濟與貿易', N'追蹤近期公開資訊中的國際經濟、貿易政策及供應鏈變化，區分已知事實與分析判斷。', @now, DATEADD(DAY, 60, @now), 9001, 9001, @now),
        (N'DEMO-003', N'科技發展與數位治理', N'彙整近期人工智慧、半導體及數位治理的公開發展，說明來源與可能影響。', @now, NULL, 9001, 9001, @now),
        (N'DEMO-004', N'氣候與災害應變', N'整理近期氣候風險、自然災害及公共應變措施的公開報導，保留時間及地點證據。', @now, DATEADD(DAY, 90, @now), NULL, NULL, @now),
        (N'DEMO-005', N'海運與物流趨勢', N'追蹤公開資訊中的海運、港口及物流供應鏈動態，整理事件、來源及不確定性。', @now, DATEADD(DAY, 30, @now), 9001, 9001, @now);
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;

SELECT COUNT_BIG(*) AS demo_row_count FROM dbo.SRAF_Requirement_Demo;
