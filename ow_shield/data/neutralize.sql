-- a test copy must not post to the production chat channels
DELETE FROM waf_alert_message;
UPDATE waf_alert_channel SET active = false;
-- nor download blocklists
UPDATE waf_blocklist SET action = 'off';
-- nor the country database, nor keep the license key
UPDATE waf_config SET country_source = 'none', maxmind_key = NULL;
-- nor ask another service about passwords
UPDATE waf_config SET check_leaked_passwords = false;
