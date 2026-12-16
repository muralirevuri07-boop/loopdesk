from rest_framework.routers import SimpleRouter

from .views import KnowledgeDocViewSet

router = SimpleRouter()
router.register("knowledge", KnowledgeDocViewSet, basename="knowledge")
urlpatterns = router.urls
