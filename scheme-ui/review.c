#include <gtk/gtk.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#include "scheme-private.h"

struct review {
    GtkWindow *window;
    GtkBox *content;
    GMainLoop *loop;
    bool check;
    bool presented;
};

static const char *one_string(scheme *interpreter, pointer arguments)
{
    if (list_length(interpreter, arguments) != 1 || !is_string(pair_car(arguments)))
        return NULL;
    return string_value(pair_car(arguments));
}

static gboolean close_window(GtkWindow *window, gpointer data)
{
    (void)window;
    g_main_loop_quit(data);
    return TRUE;
}

static pointer open_window(scheme *interpreter, pointer arguments)
{
    struct review *review = interpreter->ext_data;
    const char *title = one_string(interpreter, arguments);
    if (!title || review->window)
        return interpreter->F;
    review->window = GTK_WINDOW(gtk_window_new());
    gtk_window_set_title(review->window, title);
    gtk_window_set_default_size(review->window, 620, 360);
    GtkWidget *scroll = gtk_scrolled_window_new();
    review->content = GTK_BOX(gtk_box_new(GTK_ORIENTATION_VERTICAL, 12));
    GtkWidget *content = GTK_WIDGET(review->content);
    gtk_widget_set_margin_top(content, 24);
    gtk_widget_set_margin_bottom(content, 24);
    gtk_widget_set_margin_start(content, 24);
    gtk_widget_set_margin_end(content, 24);
    gtk_scrolled_window_set_child(GTK_SCROLLED_WINDOW(scroll), content);
    gtk_window_set_child(review->window, scroll);
    return interpreter->T;
}

static pointer append_label(scheme *interpreter, pointer arguments)
{
    struct review *review = interpreter->ext_data;
    const char *text = one_string(interpreter, arguments);
    if (!text || !review->content)
        return interpreter->F;
    GtkWidget *label = gtk_label_new(text);
    gtk_label_set_wrap(GTK_LABEL(label), TRUE);
    gtk_label_set_selectable(GTK_LABEL(label), TRUE);
    gtk_label_set_xalign(GTK_LABEL(label), 0);
    gtk_box_append(review->content, label);
    return interpreter->T;
}

static pointer present_review(scheme *interpreter, pointer arguments)
{
    struct review *review = interpreter->ext_data;
    if (arguments != interpreter->NIL || !review->window ||
        !gtk_widget_get_first_child(GTK_WIDGET(review->content)) || review->presented)
        return interpreter->F;
    review->presented = true;
    if (!review->check) {
        g_signal_connect(review->window, "close-request", G_CALLBACK(close_window), review->loop);
        gtk_window_present(review->window);
        g_main_loop_run(review->loop);
    }
    return interpreter->T;
}

int main(int argc, char **argv)
{
    bool check = argc == 4 && strcmp(argv[1], "--check") == 0;
    if (argc != 3 && !check) {
        g_printerr("Usage: slate-review [--check] REVIEW.scm REVIEW_TEXT\n");
        return 2;
    }
    if (!gtk_init_check()) {
        g_printerr("slate-review: GTK display is unavailable\n");
        return 1;
    }

    const char *script = argv[1 + check];
    g_autofree char *source = NULL;
    g_autoptr(GError) error = NULL;
    if (!g_file_get_contents(script, &source, NULL, &error)) {
        g_printerr("slate-review: %s\n", error->message);
        return 1;
    }
    scheme *interpreter = scheme_init_new();
    if (!interpreter)
        return 1;
    struct review review = {.loop = g_main_loop_new(NULL, FALSE), .check = check};
    interpreter->ext_data = &review;
    scheme_set_input_port_file(interpreter, stdin);
    scheme_set_output_port_file(interpreter, stdout);
    scheme_registerable operations[] = {
        {open_window, "gtk-window"}, {append_label, "gtk-label"}, {present_review, "gtk-present"}
    };
    scheme_register_foreign_func_list(interpreter, operations, G_N_ELEMENTS(operations));
    scheme_define(interpreter, interpreter->global_env,
                  mk_symbol(interpreter, "review-text"), mk_string(interpreter, argv[2 + check]));
    scheme_load_string(interpreter, source);

    int result = interpreter->retcode || !review.presented;
    if (review.window)
        gtk_window_destroy(review.window);
    g_main_loop_unref(review.loop);
    scheme_deinit(interpreter);
    free(interpreter);
    if (check && result == 0)
        puts("Slate Scheme GTK review constructed");
    return result;
}
