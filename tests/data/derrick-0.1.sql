-- A database made by Derrick 0.1 (commit bd8c029), with one conversation and one approval.
PRAGMA user_version = 1;
CREATE TABLE approved_instructions (
	workspace VARCHAR NOT NULL,
	sha256 VARCHAR NOT NULL,
	PRIMARY KEY (workspace)
);
INSERT INTO "approved_instructions" VALUES('/home/user/project','3daa6bb31940f085636347a3b35f70c917d89e6cde3ed69c46d31e148a607df1');
CREATE TABLE audit (
	id VARCHAR NOT NULL,
	time VARCHAR NOT NULL,
	task_id VARCHAR NOT NULL,
	session_id VARCHAR NOT NULL,
	origin VARCHAR NOT NULL,
	tool VARCHAR NOT NULL,
	arguments VARCHAR NOT NULL,
	decision VARCHAR NOT NULL,
	decided_by VARCHAR NOT NULL,
	status VARCHAR,
	error VARCHAR,
	duration_seconds FLOAT,
	PRIMARY KEY (id)
);
CREATE TABLE messages (
	session_id VARCHAR NOT NULL,
	position INTEGER NOT NULL,
	data VARCHAR NOT NULL,
	PRIMARY KEY (session_id, position)
);
INSERT INTO "messages" VALUES('s-old-1',0,'{"role":"user","content":"fix the parser"}');
INSERT INTO "messages" VALUES('s-old-1',1,'{"role":"assistant","content":"Fixed it.","tool_calls":[]}');
INSERT INTO "messages" VALUES('s-old-1',2,'{"role":"user","content":"and add a test"}');
CREATE TABLE sessions (
	id VARCHAR NOT NULL,
	title VARCHAR NOT NULL,
	origin VARCHAR NOT NULL,
	workspace VARCHAR,
	created_at VARCHAR NOT NULL,
	updated_at VARCHAR NOT NULL,
	PRIMARY KEY (id)
);
INSERT INTO "sessions" VALUES('s-old-1','fix the parser','cli','/home/user/project','2026-12-12T05:13:46.810045+00:00','2026-12-12T05:13:46.813802+00:00');
CREATE INDEX ix_audit_task_id ON audit (task_id);
CREATE INDEX ix_audit_time ON audit (time);
CREATE INDEX ix_sessions_updated_at ON sessions (updated_at);
