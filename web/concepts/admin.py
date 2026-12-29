from django.contrib import admin

from .models import CategorizerResult, Item, ItemRelationship, Relationship


class ItemAdmin(admin.ModelAdmin):
    list_display = ["source", "identifier", "name"]
    search_fields = ["identifier", "name"]
    list_filter = ["source", "is_reference"]


class RelationshipAdmin(admin.ModelAdmin):
    list_display = ["name", "source", "identifier"]


class ItemRelationshipAdmin(admin.ModelAdmin):
    list_display = ["source_item", "relationship", "target_item"]
    list_filter = ["relationship"]
    list_select_related = ["source_item", "relationship", "target_item"]
    raw_id_fields = ["source_item", "target_item"]
    search_fields = ["source_item__name", "target_item__name"]


class CategorizerResultAdmin(admin.ModelAdmin):
    list_display = [
        "item",
        "llm_type",
        "result_answer",
        "result_confidence",
        "created_at",
    ]
    search_fields = ["item__name", "item__identifier"]
    list_filter = ["llm_type", "result_answer", "created_at"]
    readonly_fields = ["created_at", "updated_at"]
    ordering = ["-created_at"]


admin.site.register(Item, ItemAdmin)
admin.site.register(Relationship, RelationshipAdmin)
admin.site.register(ItemRelationship, ItemRelationshipAdmin)
admin.site.register(CategorizerResult, CategorizerResultAdmin)
