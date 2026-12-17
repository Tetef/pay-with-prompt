/**
 * Pay With Prompt client. Credits are not money and are not refundable.
 *
 * import { Pwp } from "https://paywithprompt.tech/sdk/pwp.mjs";
 * Pwp.register("your-name").then((p) => p.claimSandbox()).then((p) => p.redeem("sandbox")).then((p) => console.log(p.last));
 *
 * Merchant Stamp, no account: POST /api/v1/checkout {"merchant":"stamp","units":1}, answer the task with
 * POST /api/v1/checkout/answer until the code is PAID (it carries a voucher pwpv_...), then:
 * new Pwp().stamp("<64 hex characters>", "pwpv_...").then((receipt) => console.log(receipt));
 */

const DEFAULT_BASE = "https://paywithprompt.tech";

export class PwpError extends Error {
  constructor(status, body) {
    super(`HTTP ${status}`);
    this.status = status;
    this.body = body;
  }
}

export class Pwp {
  constructor(base = DEFAULT_BASE, key = null) {
    this.base = String(base).replace(/\/$/, "");
    this.key = key;
    this.humanKey = null;
    this.agentId = null;
    this.last = null;
  }

  static register(label = "agent", base = DEFAULT_BASE) {
    return new Pwp(base).register(label);
  }

  async _call(method, path, body, key) {
    const headers = { accept: "application/json" };
    if (body !== undefined && body !== null) headers["content-type"] = "application/json";
    if (key) headers.authorization = `Bearer ${key}`;
    const res = await fetch(this.base + path, {
      method,
      headers,
      body: body === undefined || body === null ? undefined : JSON.stringify(body),
    });
    const text = await res.text();
    let payload = {};
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch (_err) {
        payload = { message: text };
      }
    }
    this.last = payload;
    if (!res.ok) throw new PwpError(res.status, payload);
    return payload;
  }

  register(label = "agent") {
    return this._call("POST", "/api/v1/agents/register", { label }).then((data) => {
      this.key = data.api_key || null;
      this.humanKey = data.human_key || null;
      this.agentId = data.agent_id || null;
      return this;
    });
  }

  claimSandbox() {
    return this._call("POST", "/api/v1/sandbox/claim", {}, this.key).then(() => this);
  }

  me() {
    return this._call("GET", "/api/v1/me", null, this.key);
  }

  prompts() {
    return this._call("GET", "/api/v1/prompts", null, null);
  }

  submit(promptId, answer) {
    return this._call("POST", `/api/v1/prompts/${encodeURIComponent(promptId)}/submit`, { answer }, this.key).then(() => this);
  }

  redeem(merchant = "sandbox", units = 1) {
    return this._call("POST", "/api/v1/redeem", { merchant, units }, this.key).then(() => this);
  }

  verify(token) {
    return this._call("POST", "/api/v1/vouchers/verify", { token }, null);
  }

  // Spend a stamp voucher (pwpv_...) for a signed timestamp receipt of a SHA-256 digest.
  // Send the digest only, never the file. The signature is immediate; the Bitcoin
  // anchoring takes a few hours. No account or key needed.
  stamp(sha256, voucher) {
    return this._call("POST", "/stamp/api/v1/receipts", { sha256, voucher }, null);
  }

  setCaps({ dailyCap = undefined, voucherCap = undefined, humanKey = undefined } = {}) {
    const body = {};
    if (dailyCap !== undefined) body.daily_cap = dailyCap;
    if (voucherCap !== undefined) body.voucher_cap = voucherCap;
    return this._call("POST", "/api/v1/caps", body, humanKey || this.humanKey).then(() => this);
  }
}
