package com.expost.werss;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

final class Ui {
    static final int BG = Color.rgb(247, 247, 247);
    static final int BAR = Color.rgb(237, 237, 237);
    static final int SURFACE = Color.WHITE;
    static final int TEXT = Color.rgb(25, 25, 25);
    static final int MUTED = Color.rgb(136, 136, 136);
    static final int LINE = Color.rgb(229, 229, 229);
    static final int PRIMARY = Color.rgb(7, 193, 96);
    static final int DANGER = Color.rgb(250, 81, 81);
    static final int LINK = Color.rgb(87, 107, 149);
    static final int INPUT = Color.rgb(247, 247, 247);

    private Ui() {}

    static int dp(Context c, float n) {
        return (int) (n * c.getResources().getDisplayMetrics().density + 0.5f);
    }

    static TextView text(Context c, CharSequence s, float sp, int color, boolean bold) {
        TextView t = new TextView(c);
        t.setText(s == null ? "" : s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        return t;
    }

    static TextView action(Context c, String s, int color, View.OnClickListener l) {
        TextView t = text(c, s, 13, color, false);
        t.setGravity(Gravity.CENTER);
        t.setClickable(true);
        t.setFocusable(true);
        t.setPadding(dp(c, 4), dp(c, 4), dp(c, 4), dp(c, 4));
        t.setOnClickListener(l);
        return t;
    }

    static EditText input(Context c, String hint, String value, int type) {
        EditText e = new EditText(c);
        e.setHint(hint);
        e.setText(value == null ? "" : value);
        e.setSingleLine(true);
        e.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        e.setTextColor(TEXT);
        e.setHintTextColor(MUTED);
        e.setInputType(type);
        e.setBackground(round(c, SURFACE, 8));
        e.setPadding(dp(c, 12), dp(c, 10), dp(c, 12), dp(c, 10));
        return e;
    }

    static Button button(Context c, String s, int bg, int fg, View.OnClickListener l) {
        Button b = new Button(c);
        b.setText(s);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        b.setTextColor(fg);
        b.setBackground(round(c, bg, 8));
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        b.setPadding(dp(c, 12), dp(c, 12), dp(c, 12), dp(c, 12));
        b.setOnClickListener(l);
        return b;
    }

    static CheckBox check(Context c, String s) {
        CheckBox b = new CheckBox(c);
        b.setText(s);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        b.setTextColor(TEXT);
        b.setPadding(0, dp(c, 8), 0, dp(c, 8));
        return b;
    }

    static GradientDrawable round(Context c, int color, int radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    static GradientDrawable bordered(Context c, int color, int stroke, int radiusDp) {
        GradientDrawable d = round(c, color, radiusDp);
        d.setStroke(dp(c, 1), stroke);
        return d;
    }

    static View divider(Context c) {
        View v = new View(c);
        v.setBackgroundColor(LINE);
        return v;
    }

    static LinearLayout vertical(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    static LinearLayout horizontal(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    static LinearLayout.LayoutParams lp(int w, int h) {
        return new LinearLayout.LayoutParams(w, h);
    }

    static LinearLayout.LayoutParams lp(int w, int h, int weight) {
        return new LinearLayout.LayoutParams(w, h, weight);
    }

    static LinearLayout topBar(Context c, String title, String left, View.OnClickListener leftClick, View right) {
        LinearLayout bar = horizontal(c);
        bar.setBackgroundColor(BAR);
        bar.setPadding(dp(c, 4), 0, dp(c, 12), 0);
        bar.setMinimumHeight(dp(c, 56));
        TextView l = text(c, left, 26, TEXT, false);
        l.setGravity(Gravity.CENTER);
        l.setWidth(dp(c, 48));
        l.setHeight(dp(c, 56));
        l.setOnClickListener(leftClick);
        bar.addView(l);
        TextView t = text(c, title, 18, TEXT, true);
        t.setGravity(Gravity.CENTER_VERTICAL);
        t.setPadding(dp(c, 4), 0, 0, 0);
        bar.addView(t, lp(0, dp(c, 56), 1));
        if (right != null) bar.addView(right, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return bar;
    }

    static void addBorder(LinearLayout root) {
        View border = new View(root.getContext());
        border.setBackgroundColor(LINE);
        root.addView(border, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(root.getContext(), 1)));
    }

    static int initialColor(String slug) {
        int[] colors = {
                0xFF5B8FF9, 0xFF61C9A8, 0xFFF6BD16, 0xFFE8684A,
                0xFF9270CA, 0xFF3D9BE9, 0xFF7DD3A6, 0xFFD48265
        };
        int h = 0;
        for (int i = 0; i < (slug == null ? 0 : slug.length()); i++) h = h * 31 + slug.charAt(i);
        return colors[Math.abs(h) % colors.length];
    }

    static int inputTypeText() {
        return InputType.TYPE_CLASS_TEXT;
    }
}
