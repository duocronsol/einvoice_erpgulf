<!--
	The e-invoice lines an integration wrote into custom_einvoice_items, as a
	table. Read only. core/invoice_lines.py reads the same field on the server
	and checks the totals at submit. This view only shows them.
-->
<template>
	<div class="flex flex-col gap-3 text-base text-ink-gray-8">
		<p v-if="parsed.error" class="rounded bg-surface-red-1 p-3 text-ink-red-4">
			{{ parsed.error }}
		</p>
		<template v-else-if="lines.length">
			<div class="flex flex-wrap items-center gap-2">
				<span class="font-medium">{{ __("{0} lines", [lines.length]) }}</span>
				<Badge :theme="net_gap ? 'orange' : 'green'" :label="net_label" />
				<Button
					class="ml-auto"
					size="sm"
					:label="show_json ? __('Show Table') : __('Show JSON')"
					@click="show_json = !show_json"
				/>
			</div>

			<pre
				v-if="show_json"
				class="max-h-96 overflow-auto rounded bg-surface-gray-2 p-3 text-sm"
				>{{ pretty_json }}</pre
			>
			<div v-else class="max-h-[32rem] overflow-auto rounded border border-outline-gray-2">
				<table class="w-full text-sm">
					<thead class="sticky top-0 bg-surface-gray-2 text-ink-gray-6">
						<tr>
							<th
								v-for="col in COLUMNS"
								:key="col.key"
								class="whitespace-nowrap px-2 py-1.5 font-medium"
								:class="col.numeric ? 'text-right' : 'text-left'"
							>
								{{ __(col.label) }}
							</th>
						</tr>
					</thead>
					<tbody>
						<tr
							v-for="line in lines.slice(0, limit)"
							:key="line.idx"
							class="border-t border-outline-gray-1"
						>
							<td
								v-for="col in COLUMNS"
								:key="col.key"
								class="px-2 py-1"
								:class="col.numeric ? 'text-right tabular-nums' : ''"
							>
								{{ col.numeric ? number(line[col.key], col.decimals) : line[col.key] }}
							</td>
						</tr>
					</tbody>
				</table>
			</div>
			<Button
				v-if="!show_json && lines.length > limit"
				class="self-start"
				size="sm"
				:label="__('Show {0} more', [Math.min(PAGE, lines.length - limit)])"
				@click="limit += PAGE"
			/>
		</template>
	</div>
</template>

<script setup>
import { computed, ref } from "vue";
import { Badge, Button } from "frappe-ui";

const FIELD = "custom_einvoice_items";
const PAGE = 200;
const TOLERANCE = 0.01;
const COLUMNS = [
	{ key: "idx", label: "No." },
	{ key: "item_code", label: "Item Code" },
	{ key: "item_name", label: "Item Name" },
	{ key: "custom_item_type_codes", label: "Item Type" },
	{ key: "custom_hs_code_", label: "HS Code" },
	{ key: "custom_sac_code", label: "SAC Code" },
	{ key: "qty", label: "Qty", numeric: true, decimals: 3 },
	{ key: "uom", label: "UOM" },
	{ key: "rate", label: "Rate", numeric: true, decimals: 2 },
	{ key: "net_amount", label: "Net Amount", numeric: true, decimals: 2 },
	{ key: "item_tax_template", label: "Item Tax Template" },
];

const props = defineProps({
	doc: { type: Object, default: () => ({}) },
});

const __ = window.__;
const show_json = ref(false);
const limit = ref(PAGE);

const parsed = computed(() => {
	let value = props.doc[FIELD];
	if (!value) return { rows: [] };
	try {
		if (typeof value === "string") value = JSON.parse(value);
	} catch (e) {
		return { error: __("E-Invoice Lines (JSON) is not valid JSON: {0}", [e.message]) };
	}
	const rows = Array.isArray(value) ? value : value?.items;
	if (!Array.isArray(rows)) {
		return { error: __('E-Invoice Lines (JSON) must be {"items": [...]}') };
	}
	return { value, rows };
});

// Fill qty, rate and net amount from each other, as core/invoice_lines.py does.
const lines = computed(() =>
	(parsed.value.rows || []).map((row, i) => {
		const qty = flt(row.qty);
		const rate = given(row.rate) ? flt(row.rate) : qty ? flt(row.amount) / qty : 0;
		const amount = given(row.amount) ? flt(row.amount) : qty * rate;
		return {
			...row,
			idx: i + 1,
			item_name: row.item_name || row.item_code,
			qty,
			rate,
			net_amount: given(row.net_amount) ? flt(row.net_amount) : amount,
		};
	})
);

const net_total = computed(() => lines.value.reduce((sum, line) => sum + line.net_amount, 0));
const net_gap = computed(() => {
	const gap = round2(net_total.value) - round2(flt(props.doc.net_total));
	return Math.abs(gap) > TOLERANCE + 1e-9 ? gap : 0;
});
const net_label = computed(() =>
	net_gap.value
		? __("Lines differ from Net Total by {0}", [number(net_gap.value, 2)])
		: __("Lines match Net Total {0}", [number(net_total.value, 2)])
);
const pretty_json = computed(() => JSON.stringify(parsed.value.value, null, 2));

function number(value, decimals) {
	return window.format_number ? window.format_number(value, null, decimals) : flt(value).toFixed(decimals);
}

function flt(value) {
	const n = parseFloat(value);
	return Number.isFinite(n) ? n : 0;
}

function round2(value) {
	return Math.round(value * 100) / 100;
}

function given(value) {
	return value !== undefined && value !== null && value !== "";
}
</script>
