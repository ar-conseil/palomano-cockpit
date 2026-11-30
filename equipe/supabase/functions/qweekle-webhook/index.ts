// PALOMANO — réception des webhooks Qweekle (fonction Supabase « qweekle-webhook »).
// Qweekle appelle .../functions/v1/qweekle-webhook?k=<clé> à chaque réservation créée / modifiée / supprimée
// et à chaque vente. 1) qweekle_event() (schema_v12.sql) vérifie la clé et crée / met à jour la réservation.
// 2) Pour un anniversaire (ou un paiement sur sa commande), la fonction lit aussitôt la commande dans le
//    back-office Qweekle avec le compte dédié (secrets QWEEKLE_EMAIL / QWEEKLE_PASSWORD) : options (dont
//    Animateur), total, acompte et reste à payer arrivent en quelques secondes. Même logique que sync_commandes.py,
//    qui repasse régulièrement en filet de sécurité (options ajoutées sans paiement, par exemple).
// Depuis fin novembre 2026, Qweekle est sur palomano.qweekle.app : la commande est lue en JSON
// (POST /api/auth/login, GET /api/sellings/orders/{id}, montants en centimes), comme sync_commandes.py.
// Déployée sans vérification JWT : c'est la clé de l'adresse qui protège.

const SB = Deno.env.get("SUPABASE_URL")!;
const SR = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const QW = (Deno.env.get("QWEEKLE_URL") ?? "https://palomano.qweekle.app").replace(/\/$/, "");
const QU = Deno.env.get("QWEEKLE_EMAIL") ?? "";
const QP = Deno.env.get("QWEEKLE_PASSWORD") ?? "";
const UA = "Mozilla/5.0 (PalomanoDashboard)";
const H = { apikey: SR, Authorization: `Bearer ${SR}`, "Content-Type": "application/json" };

// deno-lint-ignore no-explicit-any
async function sb(path: string, init: RequestInit = {}): Promise<any> {
  const r = await fetch(`${SB}/rest/v1/${path}`, { ...init, headers: { ...H, ...(init.headers ?? {}) } });
  const t = await r.text();
  if (!r.ok) throw new Error(`supabase ${r.status} ${t.slice(0, 200)}`);
  return t ? JSON.parse(t) : null;
}

async function log(order: string, result: string) {
  try {
    await sb("qweekle_events", {
      method: "POST", headers: { Prefer: "return=minimal" },
      body: JSON.stringify({ event_type: "commande", order_id: order, label: "", result }),
    });
  } catch (_) { /* le journal ne doit jamais bloquer */ }
}

// ───────────── Session du back-office Qweekle ─────────────
class Jar {
  c = new Map<string, string>();
  take(r: Response) {
    for (const sc of r.headers.getSetCookie()) {
      const kv = sc.split(";")[0];
      const i = kv.indexOf("=");
      if (i > 0) this.c.set(kv.slice(0, i).trim(), kv.slice(i + 1));
    }
  }
  get header() { return [...this.c].map(([k, v]) => `${k}=${v}`).join("; "); }
}

// Appel JSON au back-office (la session suit les cookies, redirections comprises)
// deno-lint-ignore no-explicit-any
async function qapi(jar: Jar, path: string, body?: unknown): Promise<any> {
  let url = path.startsWith("http") ? path : QW + path;
  let method = body !== undefined ? "POST" : "GET";
  let data: string | undefined = body !== undefined ? JSON.stringify(body) : undefined;
  for (let i = 0; i < 6; i++) {
    const headers: Record<string, string> = { Cookie: jar.header, "User-Agent": UA, "Accept-Language": "fr-FR,fr",
                                              Accept: "application/json" };
    if (data) headers["Content-Type"] = "application/json";
    const r = await fetch(url, { method, headers, body: data, redirect: "manual" });
    jar.take(r);
    const loc = r.headers.get("location");
    if (r.status >= 300 && r.status < 400 && loc) {
      await r.body?.cancel();
      url = new URL(loc, url).href; method = "GET"; data = undefined;
      continue;
    }
    const t = await r.text();
    if (r.status === 401 || r.status === 419) throw new Error("session Qweekle perdue");
    if (r.status === 404) return null;
    if (!r.ok) throw new Error(`Qweekle ${r.status} sur ${new URL(url).pathname}`);
    try { return JSON.parse(t); } catch { throw new Error("réponse Qweekle non JSON (format modifié ?)"); }
  }
  throw new Error("trop de redirections Qweekle");
}

async function login(jar: Jar) {
  const r = await qapi(jar, "/api/auth/login", { username: QU, password: QP });
  if (!r?.success) throw new Error("connexion Qweekle refusée (compte dédié ?)" + (r?.message ? ` [${r.message}]` : ""));
}

// Commande à partir de l'identifiant reçu par le webhook (ou, à défaut, via la réservation)
// deno-lint-ignore no-explicit-any
async function readOrder(jar: Jar, order: string, bookingId?: string): Promise<any> {
  const direct = await qapi(jar, `/api/sellings/orders/${encodeURIComponent(order)}`).catch(() => null);
  if (direct?.order) return direct.order;
  for (const [k, v] of [["filter[order_id]", order], ["filter[order_number]", order]]) {
    const q = new URLSearchParams({ [k]: v, "filter[with_cancelled]": "true", page: "1" });
    const r = await qapi(jar, `/api/bookings?${q}`).catch(() => null);
    // deno-lint-ignore no-explicit-any
    const b = (r?.data ?? []).find((x: any) => !bookingId || x.id === bookingId) ?? r?.data?.[0];
    if (b?.order_id) {
      const o = await qapi(jar, `/api/sellings/orders/${encodeURIComponent(b.order_id)}`);
      if (o?.order) return o.order;
    }
  }
  return null;
}

type Line = { q: number; p: string; m: number | null; formule: boolean };
const FORMULE = /^(palo-?fiesta|anniversaire\b)/i;
const cents = (v: unknown) => typeof v === "number" ? Math.round(v) / 100 : null;

// deno-lint-ignore no-explicit-any
function parseOrder(o: any) {
  const out = { commande: String(o?.number ?? ""), lignes: [] as Line[], total: null as number | null,
                encaisse: null as number | null, reste: null as number | null };
  for (const it of o?.items ?? []) {
    if (it.type === "DEPOSIT" || it.type === "PAID_DEPOSIT") continue;      // acompte et sa déduction
    const label = String(it.label ?? "").trim();
    const slots = (it.bookings ?? []).length > 0;                           // porte les créneaux = la formule
    out.lignes.push({ q: Number(it.qty ?? 0), p: label, m: cents(it.amount), formule: FORMULE.test(label) || slots });
  }
  if (typeof o?.totals?.order === "number") {
    out.total = cents(o.totals.order);
    // deno-lint-ignore no-explicit-any
    const paid = (o.transactions ?? []).reduce((a: number, t: any) =>
      a + (t.refunded_at || t.is_psp_refunded ? 0 : Number(t.amount ?? 0)), 0);
    out.encaisse = cents(paid);
    out.reste = Math.max(Math.round(((out.total ?? 0) - (out.encaisse ?? 0)) * 100) / 100, 0);
  }
  return out;
}

// ───────────── Lecture de la commande d'un anniversaire ─────────────
async function refreshOrder(order: string, bookingId?: string) {
  if (!QU || !QP) return log(order, "commande non lue : compte Qweekle dédié non configuré (secrets de la fonction)");
  try {
    // Interrupteur : si la caisse utilise le même compte Qweekle, chaque connexion la déconnecterait
    const pause = await sb("sync_state?key=eq.qweekle_pause&select=key");
    if (pause?.length) return log(order, "commande non lue : lecture en pause (compte Qweekle partagé avec la caisse)");
    const rows = await sb(`anniversaires?qweekle_order=eq.${encodeURIComponent(order)}&statut=neq.annule` +
      "&select=id,date,qweekle_booking,option_animateur,commande,paiement&order=id&limit=1");
    if (!rows?.length) return log(order, "commande non lue : anniversaire introuvable");
    const a = rows[0];
    const bid = bookingId || a.qweekle_booking || undefined;
    const jar = new Jar();
    await login(jar);
    const raw = await readOrder(jar, order, bid);
    if (!raw) return log(order, "commande non lue : commande introuvable dans Qweekle");
    const o = parseOrder(raw);
    if (o.total === null && !o.lignes.length) return log(order, "commande non lue : commande illisible (format Qweekle modifié ?)");
    const opts = o.lignes.filter((l) => !l.formule).map((l) => ({ q: l.q, p: l.p }));
    const anim = opts.some((l) => /animat/i.test(l.p));
    const pay = o.total === null ? null : o.total > 0 && (o.reste ?? 0) <= 0.009 ? "paye" : (o.encaisse ?? 0) > 0 ? "acompte" : "non_paye";
    const now = new Date().toISOString();
    const patch: Record<string, unknown> = { commande: opts, commande_sync_at: now, updated_at: now };
    if (anim && !a.option_animateur) patch.option_animateur = true;   // jamais décochée
    if (pay) patch.paiement = pay;
    await sb(`anniversaires?id=eq.${a.id}`, { method: "PATCH", headers: { Prefer: "return=minimal" }, body: JSON.stringify(patch) });
    await sb("anniversaires_paiement?on_conflict=anniversaire_id", {
      method: "POST", headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
      body: JSON.stringify([{ anniversaire_id: a.id, commande: o.commande, total: o.total, encaisse: o.encaisse,
                              reste: o.reste, lignes: o.lignes.map(({ q, p, m }) => ({ q, p, m })), synced_at: now }]),
    });
    await log(order, `commande lue : ${opts.length} option(s)${anim ? " dont Animateur" : ""}` +
      (o.total !== null ? `, total ${o.total} €, reste ${o.reste} €` : ""));
  } catch (e) {
    await log(order, "erreur commande : " + (e instanceof Error ? e.message : String(e)));
  }
}

Deno.serve(async (req) => {
  if (req.method !== "POST") return new Response("Palomano · webhook Qweekle", { status: 200 });
  const k = new URL(req.url).searchParams.get("k") ?? "";
  // deno-lint-ignore no-explicit-any
  let p: any;
  try {
    p = await req.json();
  } catch {
    return new Response("JSON invalide", { status: 400 });
  }
  const r = await fetch(`${SB}/rest/v1/rpc/qweekle_event`, { method: "POST", headers: H, body: JSON.stringify({ k, p }) });
  const t = await r.text();
  if (!r.ok) return new Response(/invalide/.test(t) ? "clé invalide" : "erreur", { status: /invalide/.test(t) ? 401 : 500 });

  // Clé valide : lecture de la commande en arrière-plan (Qweekle reçoit sa réponse tout de suite)
  const et = String(p?.event_type ?? "");
  const label = String(p?.label ?? "").toLowerCase();
  let job: Promise<unknown> | null = null;
  if (/^booking\.(created|updated)$/.test(et) && label.startsWith("anniversaire") && p?.order_id) {
    job = sb(`anniversaires?qweekle_order=eq.${encodeURIComponent(p.order_id)}`, {
      method: "PATCH", headers: { Prefer: "return=minimal" }, body: JSON.stringify({ qweekle_booking: p.id }),
    }).catch(() => null).then(() => refreshOrder(p.order_id, p.id));
  } else if (et === "sale.created" && p?.origin_order_id) {
    job = refreshOrder(p.origin_order_id);    // paiement (acompte, solde) sur une commande
  }
  // deno-lint-ignore no-explicit-any
  if (job) (globalThis as any).EdgeRuntime?.waitUntil ? (globalThis as any).EdgeRuntime.waitUntil(job) : await job;
  return new Response(t, { status: 200, headers: { "Content-Type": "application/json" } });
});
