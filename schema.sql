CREATE TABLE observations (
 id INTEGER PRIMARY KEY,
 point TEXT NOT NULL CHECK(length(trim(point))>0),
 period TEXT,
 model TEXT,
 outcome TEXT NOT NULL CHECK(outcome IN ('做到','部分做到','未做到','未确认')),
 detail TEXT,
 conditions TEXT,
 evidence TEXT
);

CREATE INDEX by_point ON observations(point,model,period);

CREATE VIEW comparable AS
 SELECT * FROM observations WHERE point IN (
   SELECT point FROM observations GROUP BY point
   HAVING count(DISTINCT model)>1 OR count(DISTINCT period)>1
 );

CREATE TABLE capabilities(
 name TEXT PRIMARY KEY NOT NULL, domain TEXT NOT NULL, scope TEXT NOT NULL,
 kind TEXT NOT NULL DEFAULT '任务' CHECK(kind IN ('任务','原生输入'))
);

CREATE TABLE evidence_links(
 observation_id INTEGER NOT NULL REFERENCES observations(id) ON DELETE RESTRICT,
 capability TEXT NOT NULL REFERENCES capabilities(name),
 basis TEXT NOT NULL CHECK(basis IN ('实绩','推断','局部','尝试')),
 reason TEXT NOT NULL,
 PRIMARY KEY(observation_id,capability)
);

CREATE TABLE input_specs(
 model TEXT NOT NULL, capability TEXT NOT NULL REFERENCES capabilities(name),
 as_of TEXT NOT NULL, supported INTEGER CHECK(supported IN (0,1)),
 note TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY(model,capability,as_of)
);

CREATE VIEW models AS SELECT model FROM observations WHERE model IS NOT NULL UNION SELECT model FROM input_specs;

CREATE VIEW evidence AS
 SELECT o.model,l.capability,l.basis,l.reason,o.id,o.point,o.period,o.conditions,o.evidence,o.detail,o.outcome
 FROM observations o JOIN evidence_links l ON l.observation_id=o.id;

CREATE VIEW task_history AS
 SELECT model,point,
 CASE WHEN max(outcome='做到') THEN '能'
      WHEN max(outcome='部分做到') THEN '做成过一部分'
      WHEN max(outcome='未做到') THEN '有未完成记录，能力未知'
      ELSE '未知' END AS answer,
 group_concat(CASE WHEN outcome='做到' THEN id END) AS successes,
 group_concat(id) AS observations
 FROM observations WHERE model IS NOT NULL GROUP BY model,point;

CREATE VIEW unclassified AS SELECT * FROM observations o WHERE NOT EXISTS
 (SELECT 1 FROM evidence_links WHERE observation_id=o.id);

CREATE TABLE inferences(
 model TEXT NOT NULL, capability TEXT NOT NULL REFERENCES capabilities(name),
 judgement TEXT NOT NULL CHECK(judgement IN ('高概率能','低概率能')),
 reason TEXT NOT NULL, source TEXT, as_of TEXT NOT NULL,
 PRIMARY KEY(model,capability)
);

CREATE VIEW assignments AS
 WITH rollup AS (
 SELECT model,capability,max(basis='实绩') AS done,
 max(basis='局部') AS partial,max(basis='尝试') AS attempted,
 group_concat(DISTINCT id) AS refs
 FROM evidence WHERE basis!='推断' GROUP BY model,capability
 ), latest AS (
 SELECT * FROM input_specs a WHERE as_of=(SELECT max(as_of) FROM input_specs b WHERE b.model=a.model AND b.capability=a.capability)
 )
 SELECT c.domain,c.name AS task,m.model,
 CASE WHEN c.kind='原生输入' THEN CASE s.supported WHEN 1 THEN '原生支持' WHEN 0 THEN '原生不支持' ELSE '未知' END
 WHEN r.done THEN '能' WHEN r.partial THEN '做成过一部分'
 WHEN i.judgement IS NOT NULL THEN i.judgement
 WHEN r.attempted THEN '有未完成记录，能力未知' ELSE '未知' END AS answer,
 c.scope,coalesce(r.refs,(SELECT group_concat(id) FROM evidence e WHERE e.model=m.model AND e.capability=c.name)) refs,
 CASE WHEN c.kind='原生输入' THEN s.note WHEN NOT coalesce(r.done,0) THEN i.reason END note,
 CASE WHEN c.kind='原生输入' THEN s.source WHEN NOT coalesce(r.done,0) THEN i.source END source,
 CASE WHEN c.kind='原生输入' THEN s.as_of WHEN NOT coalesce(r.done,0) THEN i.as_of END as_of
 FROM capabilities c CROSS JOIN models m
 LEFT JOIN rollup r ON r.capability=c.name AND r.model=m.model
 LEFT JOIN latest s ON s.capability=c.name AND s.model=m.model
 LEFT JOIN inferences i ON i.capability=c.name AND i.model=m.model;

CREATE TABLE api_prices(
 model TEXT NOT NULL, as_of TEXT NOT NULL, api_model TEXT NOT NULL,
 currency TEXT NOT NULL, tier TEXT NOT NULL, min_input INTEGER NOT NULL, max_input INTEGER,
 input_per_million REAL NOT NULL, cached_per_million REAL NOT NULL, output_per_million REAL NOT NULL,
 write_short_minutes INTEGER, write_short_per_million REAL, write_long_minutes INTEGER, write_long_per_million REAL,
 source TEXT NOT NULL, conditions TEXT NOT NULL,
 PRIMARY KEY(model,as_of,currency,tier));

-- 个人评价独立保存。task 为空表示评价整个型号，score 为空表示只写判断。
CREATE TABLE opinions (
 id INTEGER PRIMARY KEY,
 author TEXT NOT NULL CHECK(length(trim(author)) > 0),
 as_of TEXT NOT NULL,
 model TEXT NOT NULL,
 task TEXT REFERENCES capabilities(name),
 comment TEXT NOT NULL CHECK(length(trim(comment)) > 0),
 score REAL,
 scale TEXT,
 CHECK(score IS NULL OR (typeof(score) IN ('integer','real') AND length(trim(coalesce(scale,''))) > 0))
);

CREATE TABLE opinion_sources (
 opinion_id INTEGER NOT NULL REFERENCES opinions(id),
 observation_id INTEGER NOT NULL REFERENCES observations(id),
 PRIMARY KEY(opinion_id, observation_id)
);
