const express = require("express");
const cors = require("cors");
const { Pool } = require("pg");
const rateLimit = require("express-rate-limit");

const app = express();
app.set("trust proxy", 1);
app.use(cors({ origin: "*" }));
app.use(express.json({ limit: "1mb" }));

const pool = new Pool({
  connectionString: process.env.DATABASE_URL,
  ssl: { rejectUnauthorized: false }
});

const seed = [
  {name:"ᴹ💎Sharjeena💎ᴾ",id:"674144783",icon:2288787,earning:2230090,validDays:11,liveMinutes:2626,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Saharaa💎ᴾ",id:"675931974",icon:449149,earning:445240,validDays:12,liveMinutes:1654,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎জেরিন💎ᴾ",id:"656914283",icon:406854,earning:403710,validDays:12,liveMinutes:1289,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Meghlaa💎ᴾ",id:"675928693",icon:403550,earning:395100,validDays:6,liveMinutes:889,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Miraa💎ᴾ",id:"675543510",icon:353812,earning:352140,validDays:4,liveMinutes:856,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Eraa💎ᴾ",id:"675925896",icon:242254,earning:235210,validDays:9,liveMinutes:961,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Tubaa💎ᴾ",id:"676138051",icon:135296,earning:131640,validDays:6,liveMinutes:476,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Anamikaa💎ᴾ",id:"675931138",icon:29645,earning:29020,validDays:3,liveMinutes:697,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎 ইরাবতী💎ᴾ",id:"676028138",icon:23272,earning:22610,validDays:6,liveMinutes:1817,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Projaapoti💎ᴾ",id:"675936703",icon:15660,earning:15660,validDays:3,liveMinutes:503,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎 Fariya💎ᴾ",id:"676029736",icon:12453,earning:11950,validDays:2,liveMinutes:307,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Zarifaa💎ᴾ",id:"675905459",icon:6110,earning:6110,validDays:2,liveMinutes:304,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎 Popy 💎ᴾ",id:"676035576",icon:4110,earning:4110,validDays:9,liveMinutes:663,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎 Etha Ahmed💎ᴾ",id:"676102460",icon:3060,earning:3060,validDays:10,liveMinutes:850,level:"Unassigned",photoUrl:""},
  {name:"💎Jayed.Khan",id:"675069511",icon:50,earning:0,validDays:0,liveMinutes:0,level:"Unassigned",photoUrl:""},
  {name:"Mission_Payback",id:"675768773",icon:0,earning:0,validDays:0,liveMinutes:0,level:"Unassigned",photoUrl:""},
  {name:"ᴹ💎Mehjaabin💎ᴾ",id:"675943708",icon:0,earning:0,validDays:0,liveMinutes:0,level:"Unassigned",photoUrl:""}
];

async function init() {
  await pool.query("CREATE TABLE IF NOT EXISTS agency_talent_data (id integer PRIMARY KEY CHECK (id = 1), agency_name text NOT NULL DEFAULT 'Mission', records jsonb NOT NULL DEFAULT '[]'::jsonb, updated_at timestamptz NOT NULL DEFAULT now())");
  await pool.query("INSERT INTO agency_talent_data (id, agency_name, records, updated_at) VALUES (1, 'Mission', $1::jsonb, now()) ON CONFLICT (id) DO NOTHING", [JSON.stringify(seed)]);
}

app.get("/health", (_req, res) => res.json({ok:true,service:"mission-agency-api"}));

app.get("/api/data", async (_req, res) => {
  try {
    const result = await pool.query("SELECT records, updated_at FROM agency_talent_data WHERE id = 1");
    if (!result.rows.length) return res.status(503).json({error:"Database is initializing. Try again shortly."});
    res.set("Cache-Control", "no-store");
    res.json({records:result.rows[0].records,updatedAt:result.rows[0].updated_at});
  } catch (error) {
    res.status(500).json({error:"Unable to read shared data."});
  }
});

app.post("/api/data", rateLimit({ windowMs: 10 * 60 * 1000, limit: 20, standardHeaders: "draft-7", legacyHeaders: false, message: { error: "Too many updates. Try again later." } }), async (req, res) => {
  try {
    const incoming = req.body && req.body.records;
    if (!Array.isArray(incoming) || incoming.length < 1 || incoming.length > 500) {
      return res.status(400).json({error:"records must be an array containing 1 to 500 talents."});
    }
    const seen = new Set();
    for (const x of incoming) {
      if (!x || typeof x.name !== "string" || !x.name.trim() || !/^\d{6,}$/.test(String(x.id || "")) ||
          !Number.isFinite(Number(x.icon)) || !Number.isFinite(Number(x.earning)) ||
          !Number.isFinite(Number(x.validDays)) || !Number.isFinite(Number(x.liveMinutes)) ||
          Number(x.icon) < 0 || Number(x.earning) < 0 || Number(x.validDays) < 0 || Number(x.liveMinutes) < 0) {
        return res.status(400).json({error:"One or more talent records contain invalid fields."});
      }
      if (seen.has(String(x.id))) return res.status(400).json({error:"Duplicate talent ID in submitted data."});
      seen.add(String(x.id));
    }
    const current = await pool.query("SELECT records FROM agency_talent_data WHERE id = 1");
    const byId = new Map((current.rows[0]?.records || []).map(x => [String(x.id), x]));
    for (const x of incoming) {
      byId.set(String(x.id), {
        name:String(x.name).slice(0,160),
        id:String(x.id),
        icon:Number(x.icon),
        earning:Number(x.earning),
        validDays:Number(x.validDays),
        liveMinutes:Number(x.liveMinutes),
        level:typeof x.level === "string" ? x.level.slice(0,60) : "Unassigned",
        photoUrl:typeof x.photoUrl === "string" && /^https:\/\/\S+$/i.test(x.photoUrl) ? x.photoUrl.slice(0,1000) : ""
      });
    }
    const records = [...byId.values()].sort((a,b) => b.earning - a.earning);
    const saved = await pool.query(
      "INSERT INTO agency_talent_data (id, agency_name, records, updated_at) VALUES (1, 'Mission', $1::jsonb, now()) ON CONFLICT (id) DO UPDATE SET records = EXCLUDED.records, updated_at = now() RETURNING records, updated_at",
      [JSON.stringify(records)]
    );
    res.set("Cache-Control", "no-store");
    res.json({records:saved.rows[0].records,updatedAt:saved.rows[0].updated_at});
  } catch (error) {
    res.status(500).json({error:"Unable to publish shared data."});
  }
});

const port = process.env.PORT || 3000;
init().then(() => app.listen(port, () => console.log("Mission Agency API listening on " + port)))
  .catch(error => { console.error("Database initialization failed", error); process.exit(1); });
