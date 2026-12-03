# Test people for the browser tests (fresh e2e database only).
from django.contrib.auth.models import User
from dash import roles
people = [("e2e_admin", "admin", "Adm"), ("e2e_lead", "admin", "Lead"), ("e2e_approver", "approver", "Appu"),
          ("e2e_analyst", "analyst", "Ana"), ("e2e_analyst2", "analyst", "Bea"), ("e2e_viewer", "viewer", "Vee")]
for name, role, first in people:
    u, _ = User.objects.get_or_create(username=name)
    u.email = name.replace("e2e_", "e2e.") + "@careers360.com"
    u.first_name, u.last_name, u.is_active = first, "E2E", True
    u.set_unusable_password()
    u.save()
    roles.set_role(u, role)
roles.transfer_ownership(User.objects.get(username="e2e_admin"), allow_any_role=True)
print("seeded", User.objects.count(), "people; owner =", roles.current_owner().username)
