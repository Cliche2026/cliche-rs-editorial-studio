<?php
/**
 * Plugin Name: Cliché Studio Helper
 * Description: Lets Cliché Editorial Studio publish safely through the REST API: exposes the idempotency key and Yoast SEO fields, and loads Instagram's embed script on posts that contain an embedded Instagram post. Does nothing else.
 * Version: 1.1.0
 * Author: Cliché
 *
 * DO NOT install on the live site without the owner's explicit authorization. Test on a staging copy first.
 */
if (!defined('ABSPATH')) { exit; }

add_action('init', function () {
    $auth = function () { return current_user_can('edit_posts'); };
    // Idempotency key: the Studio looks posts up by this before creating, so a lost response never creates a duplicate.
    register_post_meta('post', '_cliche_studio_key', [
        'type' => 'string', 'single' => true, 'show_in_rest' => true, 'auth_callback' => $auth,
    ]);
    // Yoast fields the SEO agent fills (Yoast does not expose them for writing by default).
    foreach (['_yoast_wpseo_title', '_yoast_wpseo_metadesc', '_yoast_wpseo_focuskw'] as $k) {
        register_post_meta('post', $k, ['type' => 'string', 'single' => true, 'show_in_rest' => true, 'auth_callback' => $auth]);
    }
});

// Lookup by idempotency key: GET /wp-json/wp/v2/posts?cliche_studio_key=...&status=any
add_filter('rest_post_query', function ($args, $request) {
    $key = $request->get_param('cliche_studio_key');
    // only logged-in editors (the Studio's own user) may look posts up by the Studio key
    if ($key && current_user_can('edit_posts')) {
        $args['meta_query'] = [['key' => '_cliche_studio_key', 'value' => sanitize_text_field($key)]];
    }
    return $args;
}, 10, 2);

// Instagram posts embedded by the Studio are saved as Instagram's own blockquote (the post stays on Instagram, with its
// account). The Studio's WordPress user has no unfiltered_html, so <script> is stripped from the post: the embed script
// is loaded here, only on a post that contains one. Without it the blockquote still shows as a link to the post.
add_action('wp_enqueue_scripts', function () {
    if (is_singular() && strpos((string) get_post_field('post_content', get_queried_object_id()), 'instagram-media') !== false) {
        wp_enqueue_script('instagram-embed', 'https://www.instagram.com/embed.js', [], null, ['in_footer' => true, 'strategy' => 'async']);
    }
});
