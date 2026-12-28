import { Component, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { Many2OneField, many2OneField } from "@web/views/fields/many2one/many2one_field";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

class ReceiptPhotos extends Component {
    static template = "purchase_receipt_scanner.ReceiptPhotos";
    static props = { ...standardFieldProps };

    setup() {
        this.box = useRef("box");
        this.state = useState({ index: null, zoom: 1, turn: 0 });
    }

    get photos() {
        return this.props.record.data[this.props.name].records.map((r) => r.resId);
    }

    get index() {
        return Math.min(this.state.index ?? this.photos.length - 1, this.photos.length - 1);
    }

    get url() {
        return `/web/image/purchase.scan.photo/${this.photos[this.index]}/image`;
    }

    select(index) {
        Object.assign(this.state, { index, zoom: 1, turn: 0 });
    }

    zoom(factor) {
        this.state.zoom = Math.min(6, Math.max(1, this.state.zoom * factor));
    }

    rotate() {
        this.state.turn = (this.state.turn + 90) % 360;
    }

    onClick(ev) {
        if (this.moved) {
            return;
        }
        const box = this.box.el;
        const rect = ev.target.getBoundingClientRect();
        const x = (ev.clientX - rect.left) / rect.width;
        const y = (ev.clientY - rect.top) / rect.height;
        this.state.zoom = this.state.zoom > 1 ? 1 : 2.5;
        requestAnimationFrame(() => {
            box.scrollLeft = x * box.scrollWidth - box.clientWidth / 2;
            box.scrollTop = y * box.scrollHeight - box.clientHeight / 2;
        });
    }

    onPointerDown(ev) {
        this.moved = false;
        if (ev.pointerType !== "mouse") {
            return;
        }
        ev.preventDefault();
        const box = this.box.el;
        const start = { x: ev.clientX + box.scrollLeft, y: ev.clientY + box.scrollTop };
        const first = { x: ev.clientX, y: ev.clientY };
        const move = (e) => {
            this.moved ||= Math.hypot(e.clientX - first.x, e.clientY - first.y) > 5;
            box.scrollLeft = start.x - e.clientX;
            box.scrollTop = start.y - e.clientY;
        };
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", () => window.removeEventListener("pointermove", move), { once: true });
    }
}

registry.category("fields").add("receipt_photos", {
    component: ReceiptPhotos,
    supportedTypes: ["one2many"],
    relatedFields: () => [{ name: "id", type: "integer" }],
});

class ReceiptSuggestions extends Component {
    static template = "purchase_receipt_scanner.ReceiptSuggestions";
    static props = { ...standardFieldProps, target: String };

    get options() {
        const { record, name, target } = this.props;
        const current = record.data[target];
        return (record.data[name] || []).filter((s) => s.id !== (current && current[0]));
    }

    async pick(option) {
        const { record, target } = this.props;
        await record.update({ [target]: [option.id, option.name] });
    }
}

registry.category("fields").add("receipt_suggestions", {
    component: ReceiptSuggestions,
    supportedTypes: ["json"],
    extractProps: ({ options }) => ({ target: options.target }),
});

class ReceiptProduct extends Component {
    static template = "purchase_receipt_scanner.ReceiptProduct";
    static components = { Many2OneField };
    static props = { ...Many2OneField.props };

    get options() {
        const { record, name } = this.props;
        const product = record.data[name];
        if (record.data.scan_state === "done" || (product && !record.data.product_guess)) {
            return [];
        }
        return (record.data.suggestions || []).filter((s) => s.id !== (product && product[0]));
    }

    async pick(option) {
        await this.props.record.update({ [this.props.name]: [option.id, option.name] });
    }
}

registry.category("fields").add("receipt_product", { ...many2OneField, component: ReceiptProduct });
