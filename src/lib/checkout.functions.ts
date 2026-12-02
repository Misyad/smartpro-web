import { createServerFn } from "@tanstack/react-start";

import type { CheckoutInput } from "@/server/functions";

/**
 * Client-callable wrapper for the manual-invoice flow.
 *
 * Lives in src/lib, not src/server: TanStack Start's import-protection plugin
 * blocks anything under the server/ directory from the client bundle, so a
 * straight from src/server fails the production build.
 *
 * On passing the caller's identity: this TanStack Start version does not expose
 * `request` on ServerFnCtx, and its function middleware options only carry
 * { data, context, next, method, serverFnMeta, signal }. There is no supported
 * way to read the raw Request inside a server function here.
 *
 * So the client sends its Supabase access token explicitly, and the server
 * verifies it with auth.getUser() before doing anything. That is an
 * authentication decision made on the server, not a claim trusted from the
 * client: an invalid, expired or forged token resolves to no user and the call
 * is rejected. Totals and the unique code are always computed server-side.
 */

export type ManualInvoice = {
  transactionId: string;
  code: string;
  total: number;
  uniqueCode: number;
  payableAmount: number;
  expiresAt: string | null;
};

type Result = { ok: true; invoice: ManualInvoice } | { ok: false; error: string };

export type ManualInvoiceInput = CheckoutInput & { accessToken: string };

const AUTH_HEADER = "authorization";
const BEARER = "Bearer";

export const createManualInvoiceFn = createServerFn({ method: "POST" })
  .validator((input: ManualInvoiceInput) => input)
  .handler(async ({ data }): Promise<Result> => {
    const { accessToken, ...checkout } = data;

    if (!accessToken || accessToken.length < 20) {
      return { ok: false, error: "Sesi tidak valid. Silakan masuk kembali." };
    }

    try {
      const { createManualInvoice } = await import("@/server/manual-payment");

      // Rebuild a minimal Request so the existing, already-tested helper does
      // the token verification (same code path as the webhook route).
      const synthetic = new Request("http://internal/create-manual-invoice", {
        headers: { [AUTH_HEADER]: `${BEARER} ${accessToken}` },
      });

      const invoice = await createManualInvoice(synthetic, checkout);
      return { ok: true, invoice };
    } catch (error) {
      const known =
        error instanceof Error &&
        (error.name === "PricingError" || error.name === "ManualPaymentError");
      const message = known
        ? (error as Error).message
        : "Gagal membuat pesanan. Coba lagi atau hubungi admin.";

      console.error("[createManualInvoiceFn]", error);
      return { ok: false, error: message };
    }
  });
