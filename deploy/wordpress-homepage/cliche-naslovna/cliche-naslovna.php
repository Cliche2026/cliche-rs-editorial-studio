<?php
/**
 * Plugin Name: Cliché Naslovna
 * Description: Slajder na naslovnoj uvek prikazuje 5 najnovijih tekstova, a „Najnovije“ nastavlja od šestog, bez ponavljanja. Isključivanjem dodatka naslovna se vraća na ručno istaknute tekstove.
 * Version: 1.0.0
 * Author: Cliché
 */
if (!defined('ABSPATH')) { exit; }

// The theme fills the slider with the 5 newest sticky posts. On the front page only, WordPress is told that the sticky
// posts are the 5 newest published ones. Nothing is saved: the real sticky marks stay in the database.
const CLICHE_NASLOVNA_SLIDES = 5;

add_action('wp', function () {
    if (is_admin() || !is_front_page()) { return; }

    $slider = array_map('intval', get_posts([
        'post_type' => 'post', 'post_status' => 'publish', 'has_password' => false,
        'posts_per_page' => CLICHE_NASLOVNA_SLIDES, 'orderby' => 'date', 'order' => 'DESC', 'fields' => 'ids',
    ]));
    if (!$slider) { return; }

    add_filter('pre_option_sticky_posts', function () use ($slider) { return $slider; });

    add_action('pre_get_posts', function ($q) use ($slider) {
        if (cliche_naslovna_is_latest_list($q)) {
            $q->set('post__not_in', array_unique(array_merge((array) $q->get('post__not_in'), $slider)));
        }
    });
});

// "Najnovije" is the plain list of newest posts: no category, no hand-picked ids, no search, sorted by date.
// Category sections, "Najčitanije" (sorted by views or picked by id) and the slider itself (picked by id) are left alone.
function cliche_naslovna_is_latest_list($q) {
    if ($q->is_main_query()) { return false; }
    $type = $q->get('post_type');
    if ($type && $type !== 'post' && $type !== ['post']) { return false; }
    foreach (['cat', 'category_name', 'category__in', 'category__and', 'tag', 'tag_id', 'tag__in', 'tax_query', 'p', 'name',
              'post__in', 'post_name__in', 'meta_key', 'meta_query', 's', 'author', 'author_name', 'author__in', 'date_query'] as $v) {
        if ($q->get($v)) { return false; }
    }
    $by = $q->get('orderby');
    if ($by && !in_array($by, ['date', 'post_date'], true)) { return false; }
    return strtoupper((string) $q->get('order')) !== 'ASC';
}
