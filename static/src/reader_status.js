import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

export class ReaderStatus extends Component {
    static template = "purchase_receipt_scanner.ReaderStatus";
    static props = { onReady: { type: Function, optional: true }, removable: { type: Boolean, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.state = useState({ state: "loading" });
        onWillStart(() => this.refresh());
        onWillUnmount(() => clearTimeout(this.timer));
    }

    update(status) {
        const before = this.state.state;
        Object.assign(this.state, status);
        clearTimeout(this.timer);
        if (status.state === "downloading") {
            this.timer = setTimeout(() => this.refresh(), 1500);
        } else if (status.state === "ready" && before === "downloading") {
            this.props.onReady?.();
        }
    }

    async refresh() {
        this.update(await this.orm.silent.call("purchase.scan", "reader_status", []));
    }

    async download() {
        this.update(await this.orm.call("purchase.scan", "reader_download", []));
    }

    async remove() {
        this.update(await this.orm.call("purchase.scan", "reader_remove", []));
    }
}

class ReaderStatusWidget extends Component {
    static template = "purchase_receipt_scanner.ReaderStatusWidget";
    static components = { ReaderStatus };
    static props = { ...standardWidgetProps };
}

registry.category("view_widgets").add("receipt_reader_status", { component: ReaderStatusWidget });
