-- a test copy must not post to the production chat channels
DELETE FROM waf_alert_message;
UPDATE waf_alert_channel SET active = false;
-- nor download blocklists
UPDATE waf_blocklist SET action = 'off';
