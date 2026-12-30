using System;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Filters;

namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// Refuses a request with 403 unless its user may edit loops, see <see cref="LoopPermissions"/>.
/// </summary>
[AttributeUsage(AttributeTargets.Method)]
public sealed class LoopEditorsOnlyAttribute : Attribute, IAuthorizationFilter
{
    /// <inheritdoc />
    public void OnAuthorization(AuthorizationFilterContext context)
    {
        ArgumentNullException.ThrowIfNull(context);
        if (!LoopPermissions.CanEdit(context.HttpContext.User, Plugin.Instance?.Configuration))
        {
            context.Result = new ForbidResult();
        }
    }
}
