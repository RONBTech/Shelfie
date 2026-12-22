/* Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE. */
const SUPABASE_URL = process.env.SUPABASE_URL;
const SUPABASE_KEY = process.env.SUPABASE_PUBLISHABLE_KEY;
const APP_URL = process.env.APP_URL || "";

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtNpt(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("en-US", {
    timeZone: "Asia/Kathmandu",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

const photoUrls = (value) => String(value || "").split(/\s+/).filter(Boolean);

module.exports = async function handler(req, res) {
  if (req.method !== "POST") {
    return res.status(405).json({ error: "Method not allowed" });
  }

  const resendKey = process.env.RESEND_API_KEY;
  const webhookSecret = process.env.NOTIFY_WEBHOOK_SECRET;
  const fromEmail = process.env.RESEND_FROM_EMAIL || "Shelfie <alerts@example.com>";

  if (!webhookSecret) {
    return res.status(500).json({ error: "NOTIFY_WEBHOOK_SECRET not configured" });
  }
  if (!resendKey) {
    return res.status(503).json({ sent: false, error: "RESEND_API_KEY not configured on Vercel yet" });
  }

  const body = typeof req.body === "string" ? JSON.parse(req.body || "{}") : req.body || {};
  const checkoutId = body.checkoutId;
  if (!checkoutId || typeof checkoutId !== "string") {
    return res.status(400).json({ error: "checkoutId is required" });
  }

  try {
    const rpcRes = await fetch(`${SUPABASE_URL}/rest/v1/rpc/claim_take_notification`, {
      method: "POST",
      headers: {
        apikey: SUPABASE_KEY,
        Authorization: `Bearer ${SUPABASE_KEY}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        p_checkout_id: checkoutId,
        p_secret: webhookSecret,
      }),
    });

    if (!rpcRes.ok) {
      const txt = await rpcRes.text();
      return res.status(500).json({ error: "Supabase claim failed", detail: txt });
    }

    const payload = await rpcRes.json();
    if (!payload) {
      return res.status(200).json({ sent: false, reason: "Already notified or checkout not found" });
    }

    const recipients = Array.isArray(payload.recipients) ? payload.recipients.filter(Boolean) : [];
    if (recipients.length === 0) {
      return res.status(200).json({ sent: false, reason: "No admins/managers have email alerts enabled" });
    }

    const gearTitle = payload.unit_label
      ? `${payload.equipment_name} · Unit ${payload.unit_label}`
      : payload.equipment_name;

    const subject = `Gear Taken: ${gearTitle} by ${payload.borrower_name}`;
    const html = `
      <div style="background:#0b0c0e;color:#f5f5f7;font-family:-apple-system,BlinkMacSystemFont,'Helvetica Neue',Arial,sans-serif;padding:28px 20px;line-height:1.55">
        <div style="max-width:560px;margin:0 auto;background:#141619;border:1px solid #303236;border-radius:18px;padding:24px">
          <div style="font-size:12px;letter-spacing:0.08em;text-transform:uppercase;color:#adb0b8;margin-bottom:8px">RONB Office Gear Alert</div>
          <h2 style="margin:0 0 16px;font-size:22px;color:#f5f5f7">${esc(gearTitle)}</h2>
          <table style="width:100%;border-collapse:collapse;font-size:14px">
            <tr><td style="padding:7px 0;color:#adb0b8;width:130px">Taken by</td><td style="padding:7px 0;color:#f5f5f7;font-weight:600">${esc(payload.borrower_name)}</td></tr>
            <tr><td style="padding:7px 0;color:#adb0b8">Taken at</td><td style="padding:7px 0;color:#f5f5f7">${esc(fmtNpt(payload.checked_out_at))} (NPT)</td></tr>
            ${payload.purpose ? `<tr><td style="padding:7px 0;color:#adb0b8">Shoot / Purpose</td><td style="padding:7px 0;color:#f5f5f7">${esc(payload.purpose)}</td></tr>` : ""}
            ${payload.expected_return_at ? `<tr><td style="padding:7px 0;color:#adb0b8">Expected back</td><td style="padding:7px 0;color:#fbbf24">${esc(fmtNpt(payload.expected_return_at))} (NPT)</td></tr>` : ""}
            <tr><td style="padding:7px 0;color:#adb0b8">Condition</td><td style="padding:7px 0;color:#f5f5f7;text-transform:capitalize">${esc(payload.checkout_condition)}</td></tr>
            ${payload.checkout_notes ? `<tr><td style="padding:7px 0;color:#adb0b8">Notes</td><td style="padding:7px 0;color:#f5f5f7">${esc(payload.checkout_notes)}</td></tr>` : ""}
          </table>
          ${
            photoUrls(payload.checkout_photo_url).length
              ? `<div style="margin-top:16px">
                  <div style="font-size:12px;color:#adb0b8;margin-bottom:6px">Condition photo${photoUrls(payload.checkout_photo_url).length > 1 ? "s" : ""} when taken:</div>
                  ${photoUrls(payload.checkout_photo_url)
                    .map(
                      (u) => `<a href="${esc(u)}" target="_blank" rel="noopener">
                    <img src="${esc(u)}" alt="Condition photo" style="width:100%;max-height:320px;object-fit:cover;border-radius:12px;border:1px solid #303236;display:block;margin-bottom:8px">
                  </a>`
                    )
                    .join("")}
                </div>`
              : ""
          }
          <div style="margin-top:20px">
            <a href="${APP_URL}" style="display:inline-block;background:#f5f5f7;color:#111216;text-decoration:none;font-weight:600;font-size:14px;padding:10px 20px;border-radius:999px">Open Shelfie</a>
          </div>
        </div>
      </div>
    `;

    const mailRes = await fetch("https://api.resend.com/emails", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${resendKey}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        from: fromEmail,
        to: recipients,
        subject,
        html,
      }),
    });

    const mailJson = await mailRes.json().catch(() => ({}));
    if (!mailRes.ok) {
      return res.status(502).json({ sent: false, error: "Resend error", detail: mailJson });
    }

    return res.status(200).json({ sent: true, id: mailJson.id, count: recipients.length });
  } catch (err) {
    return res.status(500).json({ sent: false, error: err.message || "Unexpected error" });
  }
};
