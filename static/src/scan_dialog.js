import { Component, onWillDestroy, onWillStart, useEffect, useRef, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { isMobileOS } from "@web/core/browser/feature_detection";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { ReaderStatus } from "./reader_status";

const MAX_SIDE = 4000;
const MAX_BYTES = 25 * 1024 * 1024;
const MAX_PHOTOS = 6;

function toBase64(blob) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result.split(",")[1]);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
    });
}

async function prepare(file) {
    if (file.size > MAX_BYTES) {
        throw new Error("O arquivo passa de 25 MB. Envie um menor.");
    }
    let bitmap;
    try {
        bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    } catch {
        // HEIC fora do Safari, PDF, TIFF: o servidor converte
        return { photo: { name: file.name, data: await toBase64(file) }, preview: null };
    }
    const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
    let blob = file;
    if (scale < 1 || !["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(bitmap.width * scale);
        canvas.height = Math.round(bitmap.height * scale);
        canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.93));
    }
    bitmap.close();
    return { photo: { name: file.name || "nota.jpg", data: await toBase64(blob) }, preview: blob };
}

export class ScanDialog extends Component {
    static template = "purchase_receipt_scanner.ScanDialog";
    static components = { Dialog, ReaderStatus };
    static props = { close: Function, scan_id: { type: Number, optional: true }, order_id: { type: Number, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.fileInput = useRef("file");
        this.cameraInput = useRef("camera");
        this.video = useRef("video");
        this.mobile = isMobileOS();
        this.webcam = Boolean(navigator.mediaDevices?.getUserMedia);
        this.state = useState({ step: "start", error: "", warning: "", items: 0, ahead: 0, retake: Boolean(this.props.scan_id), preview: null });
        this.scanId = this.props.scan_id;
        onWillStart(() => this.checkReader());
        useEffect(
            (video) => {
                if (video && this.stream) {
                    video.srcObject = this.stream;
                }
            },
            () => [this.video.el]
        );
        onWillDestroy(() => {
            this.closed = true;
            clearTimeout(this.timer);
            this.stopCamera();
            this.setPreview(null);
        });
    }

    get title() {
        return this.state.retake ? "Mais fotos da mesma nota" : "Ler nota";
    }

    async checkReader() {
        const status = await this.orm.call("purchase.scan", "reader_status", []);
        this.state.step = status.state === "ready" ? "start" : "reader";
    }

    setPreview(file) {
        if (this.state.preview) {
            URL.revokeObjectURL(this.state.preview);
        }
        this.state.preview = file && URL.createObjectURL(file);
    }

    async takePhoto() {
        this.state.error = "";
        if (this.mobile || !this.webcam) {
            this.cameraInput.el.click();
            return;
        }
        try {
            this.stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 3840 }, height: { ideal: 2160 } } });
            if (this.closed) {
                this.stopCamera();
                return;
            }
            this.state.step = "camera";
        } catch {
            this.state.error = "Não consegui abrir a câmera. Confira a permissão do navegador ou escolha uma foto salva.";
        }
    }

    stopCamera() {
        this.stream?.getTracks().forEach((track) => track.stop());
        this.stream = null;
    }

    cancelCamera() {
        this.stopCamera();
        this.state.step = "start";
    }

    async shoot() {
        const video = this.video.el;
        const canvas = document.createElement("canvas");
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        canvas.getContext("2d").drawImage(video, 0, 0);
        const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.95));
        this.stopCamera();
        await this.send([new File([blob], "nota.jpg", { type: "image/jpeg" })]);
    }

    async onFile(ev) {
        const files = [...ev.target.files];
        ev.target.value = "";
        if (files.length) {
            await this.send(files);
        }
    }

    onDrop(ev) {
        const files = [...ev.dataTransfer.files];
        if (files.length && this.state.step === "start") {
            this.send(files);
        }
    }

    async send(files) {
        this.state.error = "";
        try {
            if (files.length > MAX_PHOTOS) {
                throw new Error(`Envie até ${MAX_PHOTOS} fotos por vez.`);
            }
            const photos = [];
            for (const file of files) {
                const { photo, preview } = await prepare(file);
                photos.push(photo);
                if (photos.length === 1) {
                    this.setPreview(preview);
                }
            }
            this.state.step = "reading";
            this.state.ahead = 0;
            this.scanId = await this.orm.call("purchase.scan", "send_photos", [photos], {
                scan_id: this.scanId || false,
                order_id: this.props.order_id || false,
            });
        } catch (error) {
            this.state.step = "start";
            this.state.error = error.data?.message || error.message;
            return;
        }
        this.poll();
    }

    async poll() {
        if (this.closed) {
            return;
        }
        let info;
        try {
            info = await this.orm.silent.call("purchase.scan", "poll", [[this.scanId]]);
            if (info.stalled) {
                info = await this.orm.silent.call("purchase.scan", "read_now", [[this.scanId]]);
            }
        } catch (error) {
            if (error.data) {
                this.state.step = "failed";
                this.state.error = error.data.message;
                return;
            }
            info = { state: "reading" };
        }
        if (this.closed) {
            return;
        }
        if (["queued", "reading"].includes(info.state)) {
            this.state.ahead = info.ahead || 0;
            this.timer = setTimeout(() => this.poll(), 1000);
        } else if (info.state === "error") {
            this.state.step = "failed";
            this.state.error = info.error;
        } else if (info.photo_warning && !info.matches) {
            Object.assign(this.state, { step: "bad", warning: info.photo_warning, items: info.items });
        } else {
            await this.review();
        }
    }

    retake() {
        this.state.retake = true;
        this.state.step = "start";
    }

    async review() {
        const action = await this.orm.call("purchase.scan", "action_open", [[this.scanId]]);
        await this.action.doAction(action, { clearBreadcrumbs: false, stackPosition: this.props.scan_id ? "replaceCurrentAction" : undefined });
        this.props.close();
    }
}

registry.category("actions").add("purchase_receipt_scanner.scan", (env, action) => {
    env.services.dialog.add(ScanDialog, { ...(action.params || {}) });
});

class ScanButton extends Component {
    static template = "purchase_receipt_scanner.ScanButton";
    static props = { ...standardWidgetProps };

    setup() {
        this.dialog = useService("dialog");
    }

    async onClick() {
        const { record } = this.props;
        if (record.resId && !(await record.save())) {
            return;
        }
        this.dialog.add(ScanDialog, record.resId ? { order_id: record.resId } : {});
    }
}

registry.category("view_widgets").add("receipt_scan_button", { component: ScanButton });
