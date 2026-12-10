-- /marketmirror/sql/bootstrap.sql
-- ONE-TIME installation for a fresh local MySQL 8.4 server. Run as administrator.
-- The two CREATE USER statements return unique generated passwords. Copy them into .env.
-- Do not capture output in shared logs. Do not rerun against existing accounts.
-- No DROP, TRUNCATE, or INSERT statements. Existing tables are not migrated.
CREATE DATABASE IF NOT EXISTS marketmirror CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS marketmirror_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
CREATE USER 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, REFERENCES, SHOW VIEW, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- This account must NEVER have privileges on the production database.
GRANT ALL PRIVILEGES ON marketmirror_test.* TO 'marketmirror_test'@'127.0.0.1';

USE marketmirror;
CREATE TABLE IF NOT EXISTS admins (
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	failures INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS automation_settings (
	`key` VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS events (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS expense_rates (
	market VARCHAR(100) NOT NULL, 
	item VARCHAR(40) NOT NULL, 
	year INTEGER NOT NULL, 
	value DOUBLE NOT NULL, 
	unit VARCHAR(40) NOT NULL, 
	source_url VARCHAR(1024) NOT NULL, 
	PRIMARY KEY (market, item, year)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS models (
	id VARCHAR(64) NOT NULL, 
	state VARCHAR(20) NOT NULL, 
	metadata_json JSON NOT NULL, 
	artifact VARCHAR(255) NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS notifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	email_status VARCHAR(20) NOT NULL, 
	acknowledged DATETIME, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS observation_revisions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS sources (
	`key` VARCHAR(40) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	retrieved_at DATETIME NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS surveys (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	answer VARCHAR(10) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_answer CHECK (answer IN ('yes','no','partly'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS admin_sessions (
	token_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	csrf VARCHAR(64) NOT NULL, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS forecast_evaluations (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	forecast DOUBLE NOT NULL, 
	actual DOUBLE NOT NULL, 
	error DOUBLE NOT NULL, 
	observed_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_forecast_actual UNIQUE (model_id, series, month, method, actual), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS forecasts (
	model_id VARCHAR(64) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	home DOUBLE NOT NULL, 
	rent DOUBLE NOT NULL, 
	stock DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, region, month), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS observations (
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	PRIMARY KEY (source, region, month), 
	FOREIGN KEY(source) REFERENCES sources (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS series_forecasts (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	as_of VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE NOT NULL, 
	high DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, series, region, month, method), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

USE marketmirror_test;
CREATE TABLE IF NOT EXISTS admins (
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	failures INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS automation_settings (
	`key` VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS events (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS expense_rates (
	market VARCHAR(100) NOT NULL, 
	item VARCHAR(40) NOT NULL, 
	year INTEGER NOT NULL, 
	value DOUBLE NOT NULL, 
	unit VARCHAR(40) NOT NULL, 
	source_url VARCHAR(1024) NOT NULL, 
	PRIMARY KEY (market, item, year)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS models (
	id VARCHAR(64) NOT NULL, 
	state VARCHAR(20) NOT NULL, 
	metadata_json JSON NOT NULL, 
	artifact VARCHAR(255) NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS notifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	email_status VARCHAR(20) NOT NULL, 
	acknowledged DATETIME, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS observation_revisions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS sources (
	`key` VARCHAR(40) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	retrieved_at DATETIME NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS surveys (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	answer VARCHAR(10) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_answer CHECK (answer IN ('yes','no','partly'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS admin_sessions (
	token_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	csrf VARCHAR(64) NOT NULL, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS forecast_evaluations (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	forecast DOUBLE NOT NULL, 
	actual DOUBLE NOT NULL, 
	error DOUBLE NOT NULL, 
	observed_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_forecast_actual UNIQUE (model_id, series, month, method, actual), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS forecasts (
	model_id VARCHAR(64) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	home DOUBLE NOT NULL, 
	rent DOUBLE NOT NULL, 
	stock DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, region, month), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS observations (
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	PRIMARY KEY (source, region, month), 
	FOREIGN KEY(source) REFERENCES sources (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS series_forecasts (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	as_of VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE NOT NULL, 
	high DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, series, region, month, method), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;
