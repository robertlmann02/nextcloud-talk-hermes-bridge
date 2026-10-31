"""Verify uploaded-PDF extraction is wired into signed-event processing."""
import importlib
import json
import unittest
from unittest import mock


def payload(file_info, *, params_key="file"):
    return {
        "type": "Create", "actor": {"id": "users/alex", "name": "Alex"},
        "object": {"type": "Note", "id": 42, "content": json.dumps({
            "message": "{file}", "parameters": {params_key: file_info},
        })}, "target": {"id": "example-room"},
    }


class DocumentIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.bridge = importlib.import_module("nextcloud_talk_hermes_bridge.bridge")

    def test_pdf_mime_passes_only_derived_user_id(self):
        info = {"type": "file", "name": "document", "mimetype": "application/pdf; charset=binary"}
        with mock.patch.object(self.bridge, "describe_talk_pdf_for_hermes", return_value="EXTRACTED_PDF_TEXT") as read:
            event = self.bridge.extract(payload(info))
        read.assert_called_once_with({"file": info}, actor_user_id="alex")
        self.assertIn("EXTRACTED_PDF_TEXT", event["message"])

    def test_typed_pdf_file_parameter_and_extension_are_supported(self):
        info = {"type": "file", "name": "Report.PDF", "path": "Talk/Report.PDF"}
        with mock.patch.object(self.bridge, "describe_talk_pdf_for_hermes", return_value="EXTRACTED_PDF_TEXT") as read:
            event = self.bridge.extract(payload(info, params_key="uploaded"))
        read.assert_called_once_with({"uploaded": info}, actor_user_id="alex")
        self.assertIn("EXTRACTED_PDF_TEXT", event["message"])

    def test_missing_document_backend_preserves_attachment_and_honest_fallback(self):
        with mock.patch.object(self.bridge, "describe_talk_pdf_for_hermes", return_value=""):
            event = self.bridge.extract(payload({"type": "file", "name": "report.pdf"}))
        self.assertIn("report.pdf", event["message"])
        self.assertIn("Do not claim its contents were inspected", event["message"])

    def test_other_uploads_do_not_invoke_pdf_reader(self):
        with mock.patch.object(self.bridge, "describe_talk_pdf_for_hermes") as read:
            event = self.bridge.extract(payload({"type": "file", "name": "notes.txt", "mimetype": "text/plain"}))
        read.assert_not_called()
        self.assertIn("notes.txt", event["message"])


if __name__ == "__main__":
    unittest.main()
