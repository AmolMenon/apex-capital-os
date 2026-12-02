-- Run once by the postgres image on first start (docker-compose.yml).
-- The test suite rebuilds this database's schema on every session.
CREATE DATABASE apex_test;
