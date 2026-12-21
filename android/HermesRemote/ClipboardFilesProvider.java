package cn.xjann.remote;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;

/** Read-only content provider exposing clipboard images/files to other apps when pasted. */
public final class ClipboardFilesProvider extends ContentProvider {
    public static final String AUTHORITY = "cn.xjann.remote.clipboard";

    @Override public boolean onCreate() { return true; }

    File fileFor(Uri uri) throws FileNotFoundException {
        String name = uri == null ? null : uri.getLastPathSegment();
        if (name == null || name.isEmpty() || name.contains("/") || name.contains("\\") || name.contains(".."))
            throw new FileNotFoundException("bad name");
        if (getContext() == null) throw new FileNotFoundException("no context");
        File dir = new File(getContext().getFilesDir(), "clipboard");
        try {
            String base = dir.getCanonicalPath();
            File f = new File(dir, name);
            if (!f.getCanonicalPath().startsWith(base + File.separator)) throw new FileNotFoundException("bad path");
            return f;
        } catch (java.io.IOException e) { throw new FileNotFoundException(e.getMessage()); }
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new FileNotFoundException("read only");
        File f = fileFor(uri);
        if (!f.isFile()) throw new FileNotFoundException("missing");
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override public String getType(Uri uri) {
        try {
            String n = fileFor(uri).getName();
            int dot = n.lastIndexOf('.');
            String ext = dot < 0 ? "" : n.substring(dot + 1).toLowerCase(java.util.Locale.ROOT);
            String t = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
            return t == null ? "application/octet-stream" : t;
        } catch (Exception e) { return "application/octet-stream"; }
    }

    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        try {
            File f = fileFor(uri);
            String[] cols = projection == null ? new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}
                    : projection;
            MatrixCursor c = new MatrixCursor(cols, 1);
            Object[] row = new Object[cols.length];
            for (int i = 0; i < cols.length; i++) {
                if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) row[i] = f.getName();
                else if (OpenableColumns.SIZE.equals(cols[i])) row[i] = f.length();
                else row[i] = null;
            }
            c.addRow(row);
            return c;
        } catch (Exception e) { return null; }
    }

    @Override public Uri insert(Uri uri, ContentValues values) { return null; }
    @Override public int delete(Uri uri, String selection, String[] selectionArgs) { return 0; }
    @Override public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) { return 0; }
}
