import factory

from accounts.models import Membership, Organization, User
from tickets.models import Ticket


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User

    username = factory.Sequence(lambda n: f"user{n}")
    email = factory.Sequence(lambda n: f"user{n}@example.com")


class OrganizationFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Organization

    name = factory.Sequence(lambda n: f"Org {n}")
    slug = factory.Sequence(lambda n: f"org-{n}")


class MembershipFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Membership

    user = factory.SubFactory(UserFactory)
    org = factory.SubFactory(OrganizationFactory)
    role = Membership.Role.VIEWER


class TicketFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Ticket

    org = factory.SubFactory(OrganizationFactory)
    subject = factory.Sequence(lambda n: f"Problem {n}")
    body = "Something is broken."
    requester_email = "customer@example.com"
