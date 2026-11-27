"""File publication regression: Windows dispatch simulated on non-Windows hosts."""
import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import semantic_product_store as p

class PublishNewFile(unittest.TestCase):
    def test_native_publish_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);src=root/'staged';dst=root/'published'
            src.write_bytes(b'complete')
            p.publish_new_file(src,dst)
            self.assertEqual(dst.read_bytes(),b'complete')
            retry=root/'retry';retry.write_bytes(b'other')
            with self.assertRaises(FileExistsError):p.publish_new_file(retry,dst)
            self.assertEqual(dst.read_bytes(),b'complete')
            self.assertEqual(retry.read_bytes(),b'other')

    def test_windows_dispatch_without_hardlinks(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);src=root/'staged';dst=root/'published'
            src.write_bytes(b'complete')
            native_rename=os.rename
            def windows_rename(a,b):
                if Path(b).exists():raise FileExistsError(errno.EEXIST,'already exists',str(b))
                native_rename(a,b)
            with patch.object(p,'_WINDOWS',True),patch.object(p.os,'link',side_effect=OSError(1,'hard link unsupported')) as link,patch.object(p.os,'rename',side_effect=windows_rename):
                p.publish_new_file(src,dst)
                self.assertFalse(src.exists());self.assertEqual(dst.read_bytes(),b'complete')
                src.write_bytes(b'other')
                with self.assertRaises(FileExistsError):p.publish_new_file(src,dst)
                link.assert_not_called();self.assertEqual(dst.read_bytes(),b'complete')

    def test_publish_failure_does_not_fallback_to_overwrite(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);src=root/'staged';dst=root/'published';src.write_bytes(b'complete')
            with patch.object(p,'_WINDOWS',True),patch.object(p.os,'rename',side_effect=PermissionError('blocked')):
                with self.assertRaises(PermissionError):p.publish_new_file(src,dst)
            self.assertFalse(dst.exists());self.assertEqual(src.read_bytes(),b'complete')
