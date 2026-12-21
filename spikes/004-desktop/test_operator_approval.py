import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from uuid import uuid4

from device_grants import DeviceGrants
from device_identity import DeviceIdentity
from windows_identity import WindowsIdentity
from operator_approval import ApprovalPanel, request_details


class ApprovalTests(unittest.TestCase):
    def test_click_releases_only_displayed_view_grant_and_cancel_denies(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            viewer = WindowsIdentity(path / 'viewer.sqlite')
            other = WindowsIdentity(path / 'other.sqlite')
            grants = DeviceGrants(path / 'grants.sqlite')
            host = DeviceIdentity(grants, uuid4())
            for approve in (False, True):
                root = tk.Tk()
                root.withdraw()
                decisions = []
                try:
                    panel = ApprovalPanel(root, request_details(viewer.public()), decisions.append, seconds=20)
                    self.assertEqual(panel.name['text'], '147kf-59')
                    self.assertIsNone(host.issue(viewer.public(), 'view'))
                    (panel.approve if approve else panel.deny).invoke()
                    panel.approve.invoke()
                    self.assertEqual(decisions, ['APPROVED_VIEW' if approve else 'DENIED'])
                    if decisions == ['APPROVED_VIEW']:
                        host.approve(viewer.public(), control=False)
                    self.assertIsNone(host.issue(other.public(), 'view'))
                    self.assertIsNone(host.issue(viewer.public(), 'control'))
                    self.assertEqual(host.issue(viewer.public(), 'view') is not None, approve)
                finally:
                    root.destroy()

    def test_expiry_cannot_be_overridden(self):
        with tempfile.TemporaryDirectory() as work:
            viewer = WindowsIdentity(Path(work) / 'viewer.sqlite')
            root = tk.Tk()
            root.withdraw()
            try:
                decisions = []
                times = iter((10, 12))
                panel = ApprovalPanel(root, request_details(viewer.public()), decisions.append, seconds=1,
                                      clock=lambda: next(times))
                panel.approve.invoke()
                self.assertEqual(decisions, ['EXPIRED'])
            finally:
                root.destroy()
