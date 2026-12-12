from django.urls import path

from . import views

urlpatterns = [
    path("search/", views.ai_search, name="ai_search"),
]