from django.urls import path

from . import order_views, payment_views, verification_views, views

urlpatterns = [
    path("", views.home, name="home"),
    path("listing/<int:listing_id>/", views.listing_detail, name="listing_detail"),
    path("listing/<int:listing_id>/report/", views.report_listing, name="report_listing"),
    path("listing/<int:listing_id>/save/", views.toggle_favorite, name="toggle_favorite"),
    path("listing/<int:listing_id>/buy/", payment_views.buy_listing, name="buy_listing"),
    path("report/thanks/", views.report_thanks, name="report_thanks"),
    path("saved/", views.favorites, name="favorites"),
    path("rules/", views.rules, name="rules"),
    path("privacy/", views.privacy, name="privacy"),
    path("help/", views.help_page, name="help"),
    path("contact/", views.contact, name="contact"),
    path("seller/<str:username>/", views.seller_profile, name="seller_profile"),
    path("seller/<str:username>/rate/", views.rate_seller, name="rate_seller"),
    path("seller/<str:username>/rate/delete/", views.delete_rating, name="delete_rating"),
    path("add-listing/", views.add_listing, name="add_listing"),
    path("my-listings/", views.my_listings, name="my_listings"),
    path("my-listings/<int:listing_id>/edit/", views.edit_listing, name="edit_listing"),
    path("my-listings/<int:listing_id>/photos/<int:image_id>/delete/", views.delete_photo, name="delete_photo"),
    path("my-listings/<int:listing_id>/sold/", views.close_listing, name="close_listing"),
    path("my-listings/<int:listing_id>/delete/", views.delete_listing, name="delete_listing"),
    # Payments
    path("payments/callback/", payment_views.payment_callback, name="payment_callback"),
    path("payments/webhook/", payment_views.paystack_webhook, name="paystack_webhook"),
    path("payouts/setup/", payment_views.payout_setup, name="payout_setup"),
    path("payouts/accept-terms/", payment_views.accept_terms, name="payout_accept_terms"),
    # Orders
    path("orders/", order_views.my_orders, name="my_orders"),
    path("sales/", order_views.sales, name="sales"),
    path("orders/<str:reference>/", order_views.order_detail, name="order_detail"),
    path("orders/<str:reference>/delivered/", order_views.mark_delivered, name="order_mark_delivered"),
    path("orders/<str:reference>/confirm/", order_views.confirm_receipt, name="order_confirm"),
    path("orders/<str:reference>/problem/", order_views.report_problem, name="order_report_problem"),
    # Verification
    path("verify/", verification_views.get_verified, name="get_verified"),
    path("verify/document/<int:request_id>/", verification_views.verification_document, name="verification_document"),
    # Installable app support
    path("manifest.webmanifest", views.manifest, name="manifest"),
    path("sw.js", views.service_worker, name="service_worker"),
    path("offline/", views.offline, name="offline"),
]