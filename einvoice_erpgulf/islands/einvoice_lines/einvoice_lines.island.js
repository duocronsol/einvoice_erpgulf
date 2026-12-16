import { mountVueIsland } from "@framework/ui/island";

import EInvoiceLines from "./EInvoiceLines.vue";

export const mount = (el, context) => mountVueIsland(el, { ...context, component: EInvoiceLines });
