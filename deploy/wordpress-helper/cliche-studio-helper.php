<?php
/**
 * Plugin Name: Cliché Studio Helper
 * Description: Lets Cliché Editorial Studio publish safely through the REST API: exposes the idempotency key and Yoast SEO fields, and loads Instagram's embed script on posts that contain an embedded Instagram post. Does nothing else.
 * Version: 1.5.0
 * Author: Cliché
 *
 * DO NOT install on the live site without the owner's explicit authorization. Test on a staging copy first.
 */
if (!defined('ABSPATH')) { exit; }

// Some hosts (Apache with PHP as CGI/FastCGI, some proxies) drop the standard Authorization header before PHP sees it,
// so WordPress answers every Studio call with 401 rest_not_logged_in although the application password is right.
// The Studio sends the same "Basic ..." value a second time in X-Cliche-Studio-Auth; when PHP got no credentials,
// this copies them to where WordPress's own application-password check reads them. Nothing is checked here:
// WordPress still validates the user and the application password itself.
// It runs as soon as this file loads.
function cliche_studio_take_auth_header() {
    if (!empty($_SERVER['PHP_AUTH_USER']) || empty($_SERVER['HTTP_X_CLICHE_STUDIO_AUTH'])) { return false; }
    $raw = (string) $_SERVER['HTTP_X_CLICHE_STUDIO_AUTH'];
    if (stripos($raw, 'basic ') !== 0) { return false; }
    $pair = base64_decode(trim(substr($raw, 6)), true);
    if ($pair === false || strpos($pair, ':') === false) { return false; }
    list($_SERVER['PHP_AUTH_USER'], $_SERVER['PHP_AUTH_PW']) = explode(':', $pair, 2);
    return true;
}
cliche_studio_take_auth_header();

// cliche.rs (2026-12-15): the credentials reach PHP, yet WordPress stays "not logged in" without an error. Cause: a
// plugin asks who the user is early (before WordPress has marked the request as a REST request), WordPress then
// skips application passwords ("not an API request") and remembers "nobody" for the rest of the request.
// 1) A /wp-json/ request that carries credentials counts as an API request from the start.
// 2) If "nobody" was still remembered, WordPress is asked once more when the REST API starts.
function cliche_studio_is_rest_url() {
    $uri = isset($_SERVER['REQUEST_URI']) ? (string) $_SERVER['REQUEST_URI'] : '';
    return strpos($uri, '/wp-json/') !== false || isset($_GET['rest_route']);
}
function cliche_studio_has_credentials() {
    return !empty($_SERVER['PHP_AUTH_USER']) || !empty($_SERVER['HTTP_AUTHORIZATION']) || !empty($_SERVER['REDIRECT_HTTP_AUTHORIZATION']);
}
add_filter('application_password_is_api_request', function ($is_api) {
    return $is_api || (cliche_studio_has_credentials() && cliche_studio_is_rest_url());
});
// 3) Last word, right before the REST API checks authentication (1.4.0 on cliche.rs: still "nobody", no error):
//    WordPress's own application-password check is run directly. Its result is used as is: a valid password logs the
//    Studio user in, a wrong one returns WordPress's own error (e.g. incorrect_password) instead of a bare 401.
add_filter('rest_authentication_errors', function ($result) {
    if (!empty($result) || is_user_logged_in() || empty($_SERVER['PHP_AUTH_USER']) || !isset($_SERVER['PHP_AUTH_PW'])) {
        return $result;
    }
    if (!function_exists('wp_authenticate_application_password')) { return $result; }
    $user = wp_authenticate_application_password(null, $_SERVER['PHP_AUTH_USER'], $_SERVER['PHP_AUTH_PW']);
    if ($user instanceof WP_User) {
        wp_set_current_user($user->ID);
        return true;
    }
    return is_wp_error($user) ? $user : $result;
}, 1);

function cliche_studio_hook_names($hook) {  // names of the functions on a hook (plugin code names, nothing private)
    global $wp_filter;
    $out = [];
    if (empty($wp_filter[$hook])) { return $out; }
    foreach ($wp_filter[$hook]->callbacks as $prio => $cbs) {
        foreach ($cbs as $cb) {
            $f = $cb['function'];
            $name = is_string($f) ? $f : (is_array($f) ? (is_object($f[0]) ? get_class($f[0]) : $f[0]) . '::' . $f[1] : 'closure');
            $out[] = $prio . ' ' . $name;
        }
    }
    return $out;
}

// Connection check for the Studio, public and read-only: only yes/no facts, never a user name or a password.
// GET /wp-json/cliche-studio/v1/diag
add_action('rest_api_init', function () {
    register_rest_route('cliche-studio/v1', '/diag', [
        'methods' => 'GET', 'permission_callback' => '__return_true',
        'callback' => function () {
            $status = $GLOBALS['wp_rest_application_password_status'] ?? null;
            return [
                'helper_version' => '1.5.0',
                'https' => is_ssl(),
                'app_passwords_supported' => function_exists('wp_is_application_passwords_supported') && wp_is_application_passwords_supported(),
                'app_passwords_available' => function_exists('wp_is_application_passwords_available') && wp_is_application_passwords_available(),
                'got_authorization_header' => !empty($_SERVER['HTTP_AUTHORIZATION']) || !empty($_SERVER['REDIRECT_HTTP_AUTHORIZATION']),
                'got_studio_header' => !empty($_SERVER['HTTP_X_CLICHE_STUDIO_AUTH']),
                'credentials_reached_php' => !empty($_SERVER['PHP_AUTH_USER']),
                'logged_in' => is_user_logged_in(),
                'app_password_error' => is_wp_error($status) ? $status->get_error_code() : null,
                'is_api_request' => (bool) apply_filters('application_password_is_api_request', defined('REST_REQUEST') && REST_REQUEST),
                'user_hooks' => cliche_studio_hook_names('determine_current_user'),
            ];
        },
    ]);
});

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
